# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

from aws_xray_sdk.core import xray_recorder
from aws_xray_sdk.ext.flask.middleware import XRayMiddleware
from aws_xray_sdk.core import patch_all

from flask import Flask, jsonify
from flask import request
from flask_cors import CORS
from opensearchpy import OpenSearch, NotFoundError, RequestsHttpConnection, AWSV4SignerAuth
import boto3
import Levenshtein

import json
import os
import pprint
import re
from collections import defaultdict

patch_all()

INDEX_DOES_NOT_EXIST = 'index_not_found_exception'
INDEX_PRODUCTS = 'products'

def use_opensearch_serverless():
    """ Determines whether OpenSearch Serverless is being used. """
    return os.environ['OPENSEARCH_DOMAIN_HOST'].endswith("aoss.amazonaws.com")

def get_opensearch_client():
    search_host = os.environ['OPENSEARCH_DOMAIN_HOST']
    search_port = os.environ.get('OPENSEARCH_DOMAIN_PORT', 443)
    
    http_auth = None
    if use_opensearch_serverless():
        region = os.environ.get('AWS_DEFAULT_REGION')
        search_host = search_host.replace("https://", "")
        http_auth=AWSV4SignerAuth(boto3.Session().get_credentials(), region, 'aoss')

    return OpenSearch(
        hosts=[{'host': search_host, 'port': search_port}],
        http_auth=http_auth,
        use_ssl=True if use_opensearch_serverless() else False,
        verify_certs=True if use_opensearch_serverless() else False,
        connection_class=RequestsHttpConnection,
        timeout=300
    )

search_client = get_opensearch_client()

# -- Logging
class LoggingMiddleware(object):
    def __init__(self, app):
        self._app = app

    def __call__(self, environ, resp):
        errorlog = environ['wsgi.errors']
        pprint.pprint(('REQUEST', environ), stream=errorlog)

        def log_response(status, headers, *args):
            pprint.pprint(('RESPONSE', status, headers), stream=errorlog)
            return resp(status, headers, *args)

        return self._app(environ, log_response)

# -- End Logging

app = Flask(__name__)
corps = CORS(app)

xray_recorder.configure(service='Search Service')
XRayMiddleware(app, xray_recorder)

# -- Exceptions
class BadRequest(Exception):
    status_code = 400

    def __init__(self, message, status_code=None, payload=None):
        Exception.__init__(self)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.payload = payload

    def to_dict(self):
        rv = dict(self.payload or ())
        rv['message'] = self.message
        return rv

# -- Utilities
def get_offset_and_size(request):
    offset = request.args.get('offset', default = 0, type = int)
    if offset < 0:
        raise BadRequest('offset must be greater than or equal to zero')
    size = request.args.get('size', default = 10, type = int)
    if size < 1:
        raise BadRequest('size must be greater than zero')

    return offset, size

# Spell correction dictionary - will be populated from search index
spell_correction_dict = {}

def build_spell_correction_dict():
    """Build a dictionary of words from the product index for spell correction."""
    global spell_correction_dict
    
    try:
        # Fetch all products to build dictionary
        results = search_client.search(index=INDEX_PRODUCTS, body={
            "size": 1000,  # Adjust based on product catalog size
            "query": {
                "match_all": {}
            },
            "_source": ["name", "category", "style", "description"]
        })
        
        word_freq = defaultdict(int)
        
        for hit in results['hits']['hits']:
            source = hit['_source']
            # Extract words from name, category, style, and description
            for field in ['name', 'category', 'style', 'description']:
                if field in source and source[field]:
                    # Tokenize and normalize words
                    words = re.findall(r'\b\w+\b', source[field].lower())
                    for word in words:
                        if len(word) > 2:  # Only consider words longer than 2 characters
                            word_freq[word] += 1
        
        spell_correction_dict = dict(word_freq)
        app.logger.info(f'Built spell correction dictionary with {len(spell_correction_dict)} words')
    except Exception as e:
        app.logger.warning(f'Could not build spell correction dictionary: {e}')
        spell_correction_dict = {}

def get_spelling_suggestion(word, max_distance=2):
    """Get spelling suggestion for a word using Levenshtein distance."""
    if not spell_correction_dict or word in spell_correction_dict:
        return None
    
    best_match = None
    best_distance = max_distance + 1
    
    # Find the closest match
    for dict_word in spell_correction_dict:
        distance = Levenshtein.distance(word, dict_word)
        if distance < best_distance and distance <= max_distance:
            best_distance = distance
            best_match = dict_word
    
    return best_match if best_match else None

def correct_search_term(search_term):
    """Attempt to correct spelling in a search term."""
    words = search_term.split()
    corrected_words = []
    has_correction = False
    
    for word in words:
        # Clean word (remove punctuation for matching)
        clean_word = re.sub(r'[^\w]', '', word.lower())
        suggestion = get_spelling_suggestion(clean_word)
        
        if suggestion and suggestion != clean_word:
            corrected_words.append(suggestion)
            has_correction = True
        else:
            corrected_words.append(word.lower())
    
    if has_correction:
        return ' '.join(corrected_words)
    return None

# -- Handlers

@app.errorhandler(BadRequest)
def handle_bad_request(error):
    response = jsonify(error.to_dict())
    response.status_code = error.status_code
    return response

@app.route('/')
def index():
    return 'Search Service'

@app.route('/search/products', methods=['GET'])
def search_products():
    search_term = request.args.get('searchTerm')
    if not search_term:
        raise BadRequest('searchTerm is required')
    
    original_search_term = search_term
    search_term = search_term.lower()

    offset, size = get_offset_and_size(request)
    collapse_size = int(max(size / 15, 15))
    app.logger.info('Searching products for "%s" starting at %d and returning %d hits with collapse size of %d',
        search_term, offset, size, collapse_size
    )

    try:
        # Initialize spell correction dictionary if not already done
        if not spell_correction_dict:
            build_spell_correction_dict()
        
        # First, try the original search term
        results = search_client.search(index = INDEX_PRODUCTS, body={
            "from": offset,
            "size": size,
            "query": {
                "dis_max" : {
                    "queries" : [
                        { "match_bool_prefix" : { "name" : { "query": search_term, "boost": 1.2 }}},
                        { "match_bool_prefix" : { "category" : search_term }},
                        { "match_bool_prefix" : { "style" : search_term }},
                        { "match_bool_prefix" : { "description" : { "query": search_term, "boost": 0.6 }}}
                    ],
                    "tie_breaker" : 0.7
                }
            },
            "fields":[
                "_id"
            ],
            "_source": False,
            "collapse": {
                "field": "category.keyword",
                "inner_hits": {
                    "name": "category_hits",
                    "size": collapse_size,
                    "fields":[
                        "_id"
                    ],
                    "_source": False
                }
            }
        })

        app.logger.debug(json.dumps(results))

        total_hits = results["hits"]["total"]["value"]
        corrected_term = None
        
        # If no results or very few results, try spell correction
        if total_hits == 0 or total_hits < 3:
            corrected_term = correct_search_term(search_term)
            
            if corrected_term and corrected_term != search_term:
                app.logger.info(f'Attempting spell correction: "{search_term}" -> "{corrected_term}"')
                
                # Try search with corrected term
                corrected_results = search_client.search(index = INDEX_PRODUCTS, body={
                    "from": offset,
                    "size": size,
                    "query": {
                        "dis_max" : {
                            "queries" : [
                                { "match_bool_prefix" : { "name" : { "query": corrected_term, "boost": 1.2 }}},
                                { "match_bool_prefix" : { "category" : corrected_term }},
                                { "match_bool_prefix" : { "style" : corrected_term }},
                                { "match_bool_prefix" : { "description" : { "query": corrected_term, "boost": 0.6 }}}
                            ],
                            "tie_breaker" : 0.7
                        }
                    },
                    "fields":[
                        "_id"
                    ],
                    "_source": False,
                    "collapse": {
                        "field": "category.keyword",
                        "inner_hits": {
                            "name": "category_hits",
                            "size": collapse_size,
                            "fields":[
                                "_id"
                            ],
                            "_source": False
                        }
                    }
                })
                
                corrected_total = corrected_results["hits"]["total"]["value"]
                
                # If corrected search has better results, use it
                if corrected_total > total_hits:
                    results = corrected_results
                    total_hits = corrected_total
                else:
                    # If corrected search doesn't improve results, don't suggest correction
                    corrected_term = None

        # Because we're collapsing results across categories, the total hits will likely be > size.
        app.logger.debug('Total hits across categories: %d', total_hits)

        cats_with_hits = len(results["hits"]["hits"])
        avg_hits_cat = int(size / cats_with_hits) if cats_with_hits > 0 else 0
        app.logger.debug('Average hits per category: %d', avg_hits_cat)
        hits_for_cats = []
        accum_hits = 0
        cats_with_more = 0

        # Determine the number of hits per category that we can use.
        for item in results['hits']['hits']:
            cat_hits = item["inner_hits"]["category_hits"]["hits"]["total"]["value"]
            if cat_hits > avg_hits_cat:
                cats_with_more += 1
            hits_this_cat = min(cat_hits, avg_hits_cat)
            accum_hits += hits_this_cat
            hits_for_cats.append([cat_hits, hits_this_cat])

        if accum_hits < size and cats_with_more:
            # Still more room available. Add more items across categories that have more than average.
            more_each = int((size - accum_hits) / cats_with_more)
            for counts in hits_for_cats:
                more_this_cat = min(more_each, counts[0] - counts[1])
                accum_hits += more_this_cat
                counts[1] += more_this_cat

        found_items = []

        for idx, item in enumerate(results['hits']['hits']):
            cat_hits = item["inner_hits"]["category_hits"]["hits"]["hits"]

            if accum_hits < size and hits_for_cats[idx][1] < hits_for_cats[idx][0]:
                # If still more room available, use first one with more to give.
                to_add = min(size - accum_hits, hits_for_cats[idx][0] - hits_for_cats[idx][1])
                hits_for_cats[idx][1] += to_add
                accum_hits += to_add

            added = 0
            for hit in cat_hits:
                found_items.append({
                    'itemId': hit['_id']
                })
                added += 1
                if added == hits_for_cats[idx][1]:
                    break

        # Build response with spell correction info
        response = {
            'found': found_items
        }
        
        # Add spell correction suggestion if applicable
        if corrected_term and corrected_term != search_term:
            response['correctedTerm'] = corrected_term
            response['originalTerm'] = original_search_term
        
        return json.dumps(response)

    except NotFoundError as e:
        if e.error == INDEX_DOES_NOT_EXIST:
            app.logger.error('Search index does not exist')
            raise BadRequest(message = 'Index does not exist yet; please complete search workshop', status_code = 404)
        raise BadRequest(message = 'Not Found', status_code = 404)

    except Exception as e:
        app.logger.exception('Unexpected error performing product search', e)
        raise BadRequest(message = 'Unhandled error', status_code = 500)

@app.route('/similar/products', methods=['GET'])
def similar_products():
    product_id = request.args.get('productId')
    if not product_id:
        raise BadRequest('productId is required')
    offset, size = get_offset_and_size(request)
    app.logger.info(f'Searching for similar products to "{product_id}" starting at {offset} and returning {size} hits')

    try:
        results = search_client.search(index = INDEX_PRODUCTS, body={
            "from": offset,
            "size": size,
                "query": {
                    "more_like_this": {
                        "fields": ["name", "category", "style", "description"],
                        "like": [{
                            "_index": INDEX_PRODUCTS,
                            "_id": product_id
                        }],
                        "min_term_freq" : 1,
                        "max_query_terms" : 10
                    }
                }
            })

        app.logger.debug(json.dumps(results))

        found_items = []

        for item in results['hits']['hits']:
            found_items.append({
                'itemId': item['_id']
            })
        return json.dumps(found_items)

    except NotFoundError as e:
        if e.error == INDEX_DOES_NOT_EXIST:
            app.logger.error('Search index does not exist')
            raise BadRequest(message = 'Index does not exist yet; please complete search workshop', status_code = 404)
        raise BadRequest(message = 'Not Found', status_code = 404)

    except Exception as e:
        app.logger.exception('Unexpected error performing similar product search', e)
        raise BadRequest(message = 'Unhandled error', status_code = 500)

if __name__ == '__main__':
    app.wsgi_app = LoggingMiddleware(app.wsgi_app)
    app.run(debug=True,host='0.0.0.0', port=80)