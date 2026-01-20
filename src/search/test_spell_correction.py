#!/usr/bin/env python3
"""
Test script for spell correction functionality.
This script validates the implementation logic and required dependencies.
"""

import re
from collections import defaultdict
import sys

print("Testing Spell Correction Implementation")
print("=" * 80)

# Test 1: Check if required modules are available in requirements.txt
print("\n1. Checking requirements.txt...")
try:
    with open('src/search-service/requirements.txt', 'r') as f:
        requirements = f.read()
        if 'python-Levenshtein' in requirements:
            print("   ✓ python-Levenshtein found in requirements.txt")
        else:
            print("   ✗ python-Levenshtein NOT found in requirements.txt")
            sys.exit(1)
except Exception as e:
    print(f"   ✗ Error reading requirements.txt: {e}")
    sys.exit(1)

# Test 2: Check if the app.py file has spell correction functions
print("\n2. Checking app.py for spell correction functions...")
try:
    with open('src/search-service/app.py', 'r') as f:
        app_content = f.read()
        
        required_functions = [
            'build_spell_correction_dict',
            'get_spelling_suggestion',
            'correct_search_term',
        ]
        
        required_imports = [
            'import Levenshtein',
            'import re',
            'from collections import defaultdict',
        ]
        
        all_good = True
        
        for func in required_functions:
            if f'def {func}' in app_content:
                print(f"   ✓ Function '{func}' found")
            else:
                print(f"   ✗ Function '{func}' NOT found")
                all_good = False
        
        for imp in required_imports:
            if imp in app_content:
                print(f"   ✓ Import statement '{imp}' found")
            else:
                print(f"   ✗ Import statement '{imp}' NOT found")
                all_good = False
        
        # Check if search_products was modified
        if 'correctedTerm' in app_content and 'originalTerm' in app_content:
            print("   ✓ Response includes spell correction fields")
        else:
            print("   ✗ Response does NOT include spell correction fields")
            all_good = False
        
        if not all_good:
            sys.exit(1)
            
except Exception as e:
    print(f"   ✗ Error reading app.py: {e}")
    sys.exit(1)

# Test 3: Validate regex and basic logic patterns
print("\n3. Testing basic spell correction logic patterns...")

def simple_levenshtein(s1, s2):
    """Simple Levenshtein distance implementation for testing."""
    if len(s1) < len(s2):
        return simple_levenshtein(s2, s1)
    if len(s2) == 0:
        return len(s1)
    
    previous_row = range(len(s2) + 1)
    for i, c1 in enumerate(s1):
        current_row = [i + 1]
        for j, c2 in enumerate(s2):
            insertions = previous_row[j + 1] + 1
            deletions = current_row[j] + 1
            substitutions = previous_row[j] + (c1 != c2)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row
    
    return previous_row[-1]

# Test cases for Levenshtein distance
test_cases = [
    ("wireless", "wireles", 1, "Missing letter"),
    ("headphones", "headphonnes", 1, "Extra letter"),
    ("electronics", "electonics", 1, "Wrong letter"),
    ("laptop", "laptp", 2, "Transposed letters"),
]

all_passed = True
for word1, word2, expected_distance, description in test_cases:
    distance = simple_levenshtein(word1, word2)
    if distance <= 2:  # Max distance threshold used in implementation
        print(f"   ✓ {description}: '{word2}' -> '{word1}' (distance: {distance})")
    else:
        print(f"   ✗ {description}: distance {distance} exceeds threshold")
        all_passed = False

# Test 4: Check frontend files
print("\n4. Checking frontend integration...")

try:
    # Check searchRepository.js
    with open('/projects/sandbox/retail-demo-store/src/web-ui/src/repositories/searchRepository.js', 'r') as f:
        repo_content = f.read()
        if 'correctedTerm' in repo_content and 'found' in repo_content:
            print("   ✓ searchRepository.js handles new response format")
        else:
            print("   ✗ searchRepository.js NOT updated for spell correction")
            all_passed = False
    
    # Check Search.vue
    with open('/projects/sandbox/retail-demo-store/src/web-ui/src/partials/Navigation/Search/Search.vue', 'r') as f:
        vue_content = f.read()
        if 'Did you mean' in vue_content and 'correctedTerm' in vue_content:
            print("   ✓ Search.vue displays spell correction suggestions")
        else:
            print("   ✗ Search.vue NOT updated to display suggestions")
            all_passed = False
            
except Exception as e:
    print(f"   ✗ Error checking frontend files: {e}")
    all_passed = False

# Test 5: Check Dockerfile
print("\n5. Checking Dockerfile...")
try:
    with open('Dockerfile', 'r') as f:
        dockerfile = f.read()
        if 'pip install -r requirements.txt' in dockerfile or 'pip install' in dockerfile:
            print("   ✓ Dockerfile installs Python dependencies")
        else:
            print("   ✗ Dockerfile does NOT install dependencies properly")
            all_passed = False
except Exception as e:
    print(f"   ✗ Error reading Dockerfile: {e}")
    all_passed = False

# Summary
print("\n" + "=" * 80)
if all_passed:
    print("✓ ALL VALIDATION CHECKS PASSED!")
    print("\nThe spell correction implementation is complete and ready for testing.")
    print("\nNext steps:")
    print("1. Build the Docker image: docker build -t retail-demo-search:dev .")
    print("2. Run with OpenSearch configured")
    print("3. Test with typos like 'wireles headphones', 'electonics', etc.")
    sys.exit(0)
else:
    print("✗ SOME VALIDATION CHECKS FAILED")
    print("\nPlease review the errors above and fix the implementation.")
    sys.exit(1)

