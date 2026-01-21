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

import json
import os
import pprint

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

# -- Handlers

@app.errorhandler(BadRequest)
def handle_bad_request(error):
    response = jsonify(error.to_dict())
    response.status_code = error.status_code
    return response

@app.route('/')
def index():
    return 'Search Service'

def get_phrase_suggestions(search_term):
    """
    Use OpenSearch phrase suggester to generate spelling corrections.
    Returns a list of suggested terms.
    """
    try:
        suggest_results = search_client.search(index=INDEX_PRODUCTS, body={
            "suggest": {
                "text": search_term,
                "phrase_suggester": {
                    "phrase": {
                        "field": "name",
                        "size": 3,
                        "gram_size": 2,
                        "direct_generator": [
                            {
                                "field": "name",
                                "suggest_mode": "always",
                                "min_word_length": 3
                            },
                            {
                                "field": "category",
                                "suggest_mode": "always",
                                "min_word_length": 3
                            },
                            {
                                "field": "description",
                                "suggest_mode": "always",
                                "min_word_length": 3
                            }
                        ],
                        "confidence": 0.0,
                        "max_errors": 2,
                        "collate": {
                            "query": {
                                "source": {
                                    "match": {
                                        "{{field_name}}": "{{suggestion}}"
                                    }
                                }
                            },
                            "params": {"field_name": "name"},
                            "prune": True
                        }
                    }
                }
            }
        })
        
        suggestions = []
        if "suggest" in suggest_results and "phrase_suggester" in suggest_results["suggest"]:
            for suggestion_group in suggest_results["suggest"]["phrase_suggester"]:
                if "options" in suggestion_group and suggestion_group["options"]:
                    for option in suggestion_group["options"]:
                        if "text" in option and option["text"] != search_term:
                            suggestions.append(option["text"])
        
        return suggestions
    except Exception as e:
        app.logger.warning(f'Error getting phrase suggestions: {e}')
        return []

def perform_fuzzy_search(search_term, offset, size, collapse_size):
    """
    Perform fuzzy search with edit distance tolerance to handle typos.
    """
    return search_client.search(index=INDEX_PRODUCTS, body={
        "from": offset,
        "size": size,
        "query": {
            "dis_max": {
                "queries": [
                    {
                        "match": {
                            "name": {
                                "query": search_term,
                                "fuzziness": "AUTO",
                                "prefix_length": 1,
                                "max_expansions": 50,
                                "boost": 1.2
                            }
                        }
                    },
                    {
                        "match": {
                            "category": {
                                "query": search_term,
                                "fuzziness": "AUTO",
                                "prefix_length": 1,
                                "max_expansions": 50
                            }
                        }
                    },
                    {
                        "match": {
                            "style": {
                                "query": search_term,
                                "fuzziness": "AUTO",
                                "prefix_length": 1,
                                "max_expansions": 50
                            }
                        }
                    },
                    {
                        "match": {
                            "description": {
                                "query": search_term,
                                "fuzziness": "AUTO",
                                "prefix_length": 1,
                                "max_expansions": 50,
                                "boost": 0.6
                            }
                        }
                    }
                ],
                "tie_breaker": 0.7
            }
        },
        "fields": ["_id"],
        "_source": False,
        "collapse": {
            "field": "category.keyword",
            "inner_hits": {
                "name": "category_hits",
                "size": collapse_size,
                "fields": ["_id"],
                "_source": False
            }
        }
    })

def process_search_results(results, size):
    """
    Process and format search results with category-based hit distribution.
    """
    total_hits = results["hits"]["total"]["value"]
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

    return found_items, total_hits

@app.route('/search/products', methods=['GET'])
def search_products():
    search_term = request.args.get('searchTerm')
    if not search_term:
        raise BadRequest('searchTerm is required')
    search_term = search_term.lower()

    offset, size = get_offset_and_size(request)
    collapse_size = int(max(size / 15, 15))
    app.logger.info('Searching products for "%s" starting at %d and returning %d hits with collapse size of %d',
        search_term, offset, size, collapse_size
    )

    try:
        # First, try exact match using match_bool_prefix (existing behavior)
        results = search_client.search(index=INDEX_PRODUCTS, body={
            "from": offset,
            "size": size,
            "query": {
                "dis_max": {
                    "queries": [
                        {"match_bool_prefix": {"name": {"query": search_term, "boost": 1.2}}},
                        {"match_bool_prefix": {"category": search_term}},
                        {"match_bool_prefix": {"style": search_term}},
                        {"match_bool_prefix": {"description": {"query": search_term, "boost": 0.6}}}
                    ],
                    "tie_breaker": 0.7
                }
            },
            "fields": ["_id"],
            "_source": False,
            "collapse": {
                "field": "category.keyword",
                "inner_hits": {
                    "name": "category_hits",
                    "size": collapse_size,
                    "fields": ["_id"],
                    "_source": False
                }
            }
        })

        app.logger.debug(json.dumps(results))

        found_items, total_hits = process_search_results(results, size)
        
        response = {
            "found_items": found_items
        }

        # If no results or very few results, try fuzzy search and get suggestions
        if total_hits == 0 or len(found_items) < 3:
            app.logger.info('Limited results (%d hits), attempting fuzzy search and getting suggestions', total_hits)
            
            # Get phrase suggestions for "Did you mean?"
            suggestions = get_phrase_suggestions(search_term)
            
            # If no exact results, automatically try fuzzy search
            if total_hits == 0:
                app.logger.info('No exact matches, performing fuzzy search')
                fuzzy_results = perform_fuzzy_search(search_term, offset, size, collapse_size)
                found_items, total_hits = process_search_results(fuzzy_results, size)
                response["found_items"] = found_items
                response["fuzzy_search_applied"] = True
            
            # Add suggestions to response if available
            if suggestions:
                response["did_you_mean"] = suggestions[0] if len(suggestions) == 1 else suggestions

        # Maintain backward compatibility: return list directly if no suggestions
        if "did_you_mean" not in response and "fuzzy_search_applied" not in response:
            return json.dumps(found_items)
        
        return json.dumps(response)

    except NotFoundError as e:
        if e.error == INDEX_DOES_NOT_EXIST:
            app.logger.error('Search index does not exist')
            raise BadRequest(message='Index does not exist yet; please complete search workshop', status_code=404)
        raise BadRequest(message='Not Found', status_code=404)

    except Exception as e:
        app.logger.exception('Unexpected error performing product search', e)
        raise BadRequest(message='Unhandled error', status_code=500)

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
