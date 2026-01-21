<template>
  <div class="d-inline-flex dropdown">
    <i :class="{ 'fa fa-search': true, 'fa-search--focused': inputFocused }" aria-hidden></i>
    <input
      type="text"
      autocomplete="off"
      data-toggle="dropdown"
      aria-haspopup="true"
      aria-expanded="false"
      id="search"
      class="input py-2"
      v-model="searchTerm"
      @focus="onInputFocus"
      @blur="onInputBlur"
    />
    <ul v-show="searchTerm !== ''" class="search-results dropdown-menu" role="menu" aria-labelledby="search">
      <li v-if="isSearching" class="text-center">
        <LoadingFallback small></LoadingFallback>
      </li>

      <li class="pr-2 pl-2 small text-secondary" v-if="searchError"><em>{{ searchError }}</em></li>

      <li v-if="didYouMeanSuggestion && !isSearching" class="did-you-mean-container pr-2 pl-2">
        <span class="did-you-mean-text">Did you mean: </span>
        <a href="#" @click.prevent="applySuggestion" class="did-you-mean-link">{{ didYouMeanSuggestion }}</a>
      </li>

      <li class="text-center text-secondary" v-if="results && results.length === 0 && !didYouMeanSuggestion">No Results</li>

      <li class="text-center text-secondary" v-if="isReranked">
        <small><i class="fa fa-user-check"></i> <em>Personalized Ranking</em></small>
      </li>

      <SearchItem
        v-for="result in results"
        :key="result.itemId"
        :product="result.product"
        :experiment="result.experiment"
        :feature="feature"
      />
    </ul>
  </div>
</template>

<script>
import { mapState, mapGetters } from 'vuex';

import { RepositoryFactory } from '@/repositories/RepositoryFactory';
import { AnalyticsHandler } from '@/analytics/AnalyticsHandler';

import SearchItem from './SearchItem/SearchItem.vue';
import LoadingFallback from '@/components/LoadingFallback/LoadingFallback.vue';

const SearchRepository = RepositoryFactory.get('search');
const RecommendationsRepository = RepositoryFactory.get('recommendations');
const ProductsRepository = RepositoryFactory.get('products')

const EXPERIMENT_FEATURE = 'search_results';

const DISPLAY_SEARCH_PAGE_SIZE = 10;
const EXTENDED_SEARCH_PAGE_SIZE = 25;

export default {
  name: 'Search',
  components: {
    LoadingFallback,
    SearchItem,
  },
  data() {
    return {
      searchTerm: '',
      inputFocused: false,
      results: null,
      isSearching: false,
      isReranked: false,
      feature: EXPERIMENT_FEATURE,
      searchError: null,
      didYouMeanSuggestion: null
    };
  },
  computed: {
    ...mapState(['user']),
    ...mapGetters(['personalizeUserID', 'personalizeRecommendationsForVisitor']),
  },
  methods: {
    onInputFocus() {
      this.inputFocused = true;
    },
    onInputBlur() {
      this.inputFocused = false;
    },
    applySuggestion() {
      if (this.didYouMeanSuggestion) {
        this.searchTerm = this.didYouMeanSuggestion;
        this.didYouMeanSuggestion = null;
      }
    },
    async search(val) {
      // If personalized ranking is going to be called, bring back more items than we
      // intend to display so we have a larger set of products to rerank before
      // trimming for final display. Particularly import for short search phrases to
      // improve the relevancy of results.
      var comp = this;
      const size = this.personalizeRecommendationsForVisitor ? EXTENDED_SEARCH_PAGE_SIZE * Math.max(1, 4 - Math.min(val.length, 3)) : DISPLAY_SEARCH_PAGE_SIZE;
      await SearchRepository.searchProducts(val, size)
        .then(response => {
          // Extract suggestion if available
          if (response.did_you_mean) {
            // Handle both string and array formats
            this.didYouMeanSuggestion = Array.isArray(response.did_you_mean) 
              ? response.did_you_mean[0] 
              : response.did_you_mean;
          } else {
            this.didYouMeanSuggestion = null;
          }
          // Return found_items for further processing
          return response.found_items;
        })
        .then(items => this.rerank(items))
        .then(items => this.lookupProducts(items))
        .then(response => AnalyticsHandler.productSearched(this.user, val, response.length))
        .catch((error) => {
          if (error.response) {
            if (error.response.status == 404) {
              comp.searchError = 'Search index not found. Please complete the search workshop.'
            } else {
              console.log(error)
              comp.searchError = `Unexpected error (${error.response.status}) encountered when performing search.`;
            }
          } else {
            console.log(error)
            comp.searchError = 'Unexpected error encountered when performing search.';
          }
        });
    },
    async rerank(items) {
      if (this.personalizeRecommendationsForVisitor && items && items.length > 0) {
        const { body } = await RecommendationsRepository.getRerankedItems(this.personalizeUserID, items, EXPERIMENT_FEATURE);
        const data = await body.json();
        this.isReranked = JSON.stringify(items) !== JSON.stringify(data);
        return data.slice(0, DISPLAY_SEARCH_PAGE_SIZE);
      } else {
        this.isReranked = false;
        return items;
      }
    },
    async lookupProducts(items) {
      if (items && items.length > 0) {
        const itemIds = items.map(item => item.itemId);

        const data = await ProductsRepository.getProduct(itemIds);
        if (Array.isArray(data)) {
          this.results = items.map((item) => ({
            ...item,
            product: data.find(({id}) => id === item.itemId)
          }));          
        } else {
          this.results = [{
            "itemId": data?.id,
            "product": data
          }]
        } 
      } else {
        this.results = []
      }
      return this.results
    }
  },
  watch: {
    async searchTerm(val) {
      if (val.length > 0) {
        this.isSearching = true;
        this.results = null;
        this.searchError = null;
        this.didYouMeanSuggestion = null;
        try {
          await this.search(val);
        } catch(error) {
          console.log("Unable to retrieve search results")
        } finally {
          this.isSearching = false;
        }
      } else {
        this.isSearching = false;
        this.isReranked = false;
        this.results = [];
        this.didYouMeanSuggestion = null;
      }
    },
  },
};
</script>

<style scoped>
.search-results {
  width: 250px;
}

.fa-search {
  position: absolute;
  left: 15px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--grey-500);
  transition: color 150ms ease-in-out;
  pointer-events: none;
}

.fa-search--focused {
  color: var(--grey-600);
}

.input {
  width: 175px;
  border-style: solid;
  border-width: 1px;
  border-color: var(--grey-500);
  border-radius: 4px;
  padding-left: 40px;
  padding-right: 30px;
  transition: border-color 150ms ease-in-out;
}

.input:focus {
  outline: none;
  border-color: var(--blue-600);
}

.did-you-mean-container {
  padding: 8px 12px;
  background-color: #f8f9fa;
  border-bottom: 1px solid #e9ecef;
  font-size: 14px;
}

.did-you-mean-text {
  color: #6c757d;
  font-style: italic;
}

.did-you-mean-link {
  color: #007bff;
  text-decoration: none;
  font-weight: 500;
  cursor: pointer;
}

.did-you-mean-link:hover {
  color: #0056b3;
  text-decoration: underline;
}

@media (min-width: 992px) {
  .input {
    width: 250px;
  }
}
</style>
