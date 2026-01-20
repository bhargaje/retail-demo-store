# Retail Demo Store Search Service

The Search web service provides a RESTful API for retrieving product information based on a search term. The [Web UI](../web-ui) makes calls to this service when a user performs a search. Internally, this service makes calls to an [OpenSearch](https://opensearch.org/) cluster for search results. When deployed on AWS, [Amazon OpenSearch Service](https://aws.amazon.com/opensearch-service/) is used. When deployed locally, a local OpenSearch node is used for searches.

When the Search service and Amazon OpenSearch are initially deployed to your AWS account, product information is not present in an index and therefore searches from the Web UI will not return results. There are two options for indexing products in OpenSearch when deploying to AWS. First, when deploying the Retail Demo Store project, the CloudFormation template has an option to index the product catalog in OpenSearch as part of the deployment process. The second option is to step through the [Search](../../workshop/0-StartHere/Search.ipynb) workshop.

When deployed to AWS, CodePipeline is used to build and deploy the Search service as a Docker container to Amazon ECS behind an Application Load Balancer. The Search service can also be run locally in a Docker container. This makes it easier to iterate on and test changes locally before commiting.

## Features

### Fuzzy Search with Spelling Correction

The search service now supports **fuzzy matching** and **spelling suggestions** to improve search accuracy when users make typos:

- **Fuzzy Matching**: Automatically finds results even when search terms contain typos (e.g., "wireles" → "wireless")
- **"Did You Mean?" Suggestions**: When search results are limited or none, the service provides spelling suggestions
- **Configurable Fuzziness**: Control the edit distance tolerance (0, 1, 2, or AUTO)
- **Multi-field Search**: Searches across product name, category, style, and description fields

#### Query Parameters

- `searchTerm` (required): The search term to query
- `fuzziness` (optional, default: "AUTO"): Edit distance for fuzzy matching
  - `"0"` - Exact matches only
  - `"1"` - Allow 1 character difference
  - `"2"` - Allow 2 character differences
  - `"AUTO"` - Automatically adjust based on term length (recommended)
- `suggestionThreshold` (optional, default: 5): Maximum results below which spelling suggestions are triggered
- `offset` (optional, default: 0): Pagination offset
- `size` (optional, default: 10): Number of results to return

#### Response Format

**Normal Response** (when sufficient results found):
```json
[
  {"itemId": "8bffb5fb-624f-48a8-a99f-b8e9c64bbe29"},
  {"itemId": "1234-5678-90ab-cdef"}
]
```

**Response with Suggestions** (when results are limited):
```json
{
  "found": 2,
  "total": 2,
  "searchTerm": "wireles",
  "suggestions": ["wireless"],
  "results": [
    {"itemId": "8bffb5fb-624f-48a8-a99f-b8e9c64bbe29"},
    {"itemId": "1234-5678-90ab-cdef"}
  ]
}
```

#### Example Usage

Search with automatic fuzzy matching:
```bash
curl "http://localhost:8006/search/products?searchTerm=headphons"
```

Search with exact matching only:
```bash
curl "http://localhost:8006/search/products?searchTerm=headphones&fuzziness=0"
```

Search with custom suggestion threshold:
```bash
curl "http://localhost:8006/search/products?searchTerm=wireles&suggestionThreshold=10"
```

## Local Development

The Search service can be built and run locally (in Docker) using Docker Compose. See the [local development instructions](../) for details. **From the `../src` directory**, run the following command to build and deploy OpenSearch and the Search service locally.

```console
foo@bar:~$ docker compose up --build opensearch search
```

Once the container is up and running, you can access it in your browser or with a utility such as [Postman](https://www.postman.com/) at [http://localhost:8006](http://localhost:8006).

### Indexing Products Locally

As explained above, when the Search service and OpenSearch are deployed, the product information does not exist in an OpenSearch index. When deploying locally, you can use the [local_index_products.py](local_index_products.py) script after starting the `opensearch` Docker container to create and load the products index.
