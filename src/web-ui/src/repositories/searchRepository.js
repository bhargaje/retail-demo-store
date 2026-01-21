// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

import { get } from 'aws-amplify/api';

const resource = "/search/products";
const apiName = 'demoServices';

export default {
    async searchProducts(val, size = 10, offset = 0) {
        if (!val || val.length == 0)
            throw "val required"
        const restOperation = get({
            apiName: apiName,
            path: resource,
            options: {
                queryParams: {
                    searchTerm: val,
                    size: size,
                    offset: offset
                }
                }
        });
        const { body } = await restOperation.response;
        const data = await body.json();
        
        // Handle both response formats: array (backward compatibility) or object with found_items
        if (Array.isArray(data)) {
            return {
                found_items: data,
                did_you_mean: null
            };
        }
        
        // New format with found_items and optional did_you_mean
        return {
            found_items: data.found_items || [],
            did_you_mean: data.did_you_mean || null
        };
    },
}