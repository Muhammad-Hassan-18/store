"""Data structures and algorithms used by the storefront and dashboard."""
import re
from collections import deque, defaultdict
from heapq import nlargest

class TrieNode:
    __slots__ = ('children', 'product_ids')
    def __init__(self):
        self.children = {}
        self.product_ids = set()

class ProductTrie:
    """Prefix index: each node stores the IDs beneath that prefix."""
    def __init__(self): self.root = TrieNode()
    def insert(self, word, product_id):
        node = self.root
        for letter in word.casefold():
            if letter not in node.children: node.children[letter] = TrieNode()
            node = node.children[letter]
            node.product_ids.add(product_id)
    def search(self, prefix):
        node = self.root
        for letter in prefix.casefold():
            node = node.children.get(letter)
            if node is None: return set()
        return set(node.product_ids)

def words(text): return re.findall(r'\w+', text.casefold())

def merge_sort(items, key):
    """Stable O(n log n) sorting, implemented without Python's sorted()."""
    if len(items) <= 1: return list(items)
    mid = len(items) // 2
    left, right = merge_sort(items[:mid], key), merge_sort(items[mid:], key)
    result, i, j = [], 0, 0
    while i < len(left) and j < len(right):
        if key(left[i]) <= key(right[j]): result.append(left[i]); i += 1
        else: result.append(right[j]); j += 1
    return result + left[i:] + right[j:]

def search_catalog(products, query='', ordering='featured'):
    trie = ProductTrie()
    for p in products:
        for word in words(p['name'] + ' ' + p['category'] + ' ' + p['branch']):
            trie.insert(word, p['id'])
    terms = words(query)
    if terms:
        ids = set.intersection(*(trie.search(term) for term in terms))
        products = [p for p in products if p['id'] in ids]
    keys = {'price-low': lambda p: p['price'], 'price-high': lambda p: -p['price'],
            'name': lambda p: p['name'].casefold(), 'stock': lambda p: -p['stock']}
    return merge_sort(products, keys[ordering]) if ordering in keys else products

def fulfillment_queue(orders):
    """FIFO queue ordered by creation time (database query supplies order)."""
    return deque(o for o in orders if o['status'] in ('placed','packed','shipped'))

def daily_totals(rows, date_field='created', value_field='total'):
    """Hash-map aggregation, expected O(n) time."""
    totals = defaultdict(int)
    for row in rows: totals[row[date_field][:10]] += row[value_field]
    return totals

def best_sellers(rows, k=5):
    """Bounded heap: O(n log k) top-k selection."""
    return nlargest(k, rows, key=lambda row: row['units'])
