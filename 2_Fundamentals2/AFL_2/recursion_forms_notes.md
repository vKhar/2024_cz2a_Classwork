# Forms of Recursive Function Implementation

## Overview

Recursive functions can be categorized by **when** the work happens relative to the recursive call.

---

## Key Definitions

### What is "Work"?

In the context of recursion, **work** refers to any computation or operation performed on data — such as:
- Arithmetic operations: `+`, `-`, `*`, `/`, `%`
- String/list concatenation: `"a" + "b"`, `[1] + [2]`
- Comparisons and logic
- Data transformations

The key question is: **when does this work happen relative to the recursive call?**

| Scenario | Example | Work Timing |
|----------|---------|-------------|
| Work BEFORE call | `rec(acc + x)` | Computed before entering recursion |
| Work AFTER call | `x + rec(...)` | Computed after recursion returns |

### What is an Accumulator?

An **accumulator** is a parameter that carries the **partial result** through each recursive call. Instead of waiting for the recursion to return before computing, the result is built up incrementally and passed forward. It is used ONLY in a tail-recursive calls

```python
# WITHOUT accumulator (non-tail)
def sum_list(lst):
    if len(lst) == 0:
        return 0
    return lst[0] + sum_list(lst[1:])  # Must WAIT for result, then add

# WITH accumulator (tail)
def sum_list(lst, acc=0):      # acc = accumulator, starts at 0
    if len(lst) == 0:
        return acc              # Return the accumulated result
    return sum_list(lst[1:], acc + lst[0])  # Pass updated total forward
```

**Key insight:** The accumulator transforms "work after the call" into "work before the call" by computing the result incrementally and passing it as an argument.

---

## 1. Tail Recursion

The recursive call is the **last operation** — no work happens after the call returns.

### Characteristics
- Result is passed forward via accumulator parameter
- Can be optimized to iterative loop (tail-call optimization)
- Memory efficient (constant stack space in optimized languages)

### Pattern
```python
def func(data, accumulator=initial_value):
    if base_case:
        return accumulator
    return func(reduced_data, updated_accumulator)  # LAST operation
```

### Example: Sum with Accumulator
```python
def sum_tail(lst, acc=0):
    if len(lst) == 0:
        return acc
    return sum_tail(lst[1:], acc + lst[0])  # Pass result forward

# Trace: sum_tail([1,2,3], 0)
#      → sum_tail([2,3], 1)
#      → sum_tail([3], 3)
#      → sum_tail([], 6)
#      → 6
```

---

## 2. Non-Tail Recursion

Work happens **after** the recursive call returns — results must be collected/combined.

### Characteristics
- Cannot be trivially optimized to iteration
- Uses more stack space (each call waits for result)
- Often more intuitive to write

---

### 2.1 Non-Tail: Accumulate After Call

The classic form where you combine current value with recursive result.

```python
def func(data):
    if base_case:
        return base_value
    return current_value ⊕ func(reduced_data)  # Work AFTER call
```

### Example: Factorial
```python
def factorial(n):
    if n == 0:
        return 1
    return n * factorial(n - 1)  # Multiply AFTER call returns

# Trace: factorial(4)
#      → 4 * factorial(3)
#      → 4 * (3 * factorial(2))
#      → 4 * (3 * (2 * factorial(1)))
#      → 4 * (3 * (2 * (1 * 1)))
#      → 24
```

---

### 2.2 Non-Tail: Concatenation Order Matters

When the combining operation is **non-commutative** (e.g., string/list concatenation), the order affects the result.

#### Form A: Current FIRST, then recursive result
```python
def build_forward(chars):
    if len(chars) == 0:
        return ""
    return chars[0] + build_forward(chars[1:])

# Result: 'abcd' (original order)
# Trace: 'a' + ('b' + ('c' + ('d' + '')))
```

#### Form B: Recursive result FIRST, then current
```python
def build_reverse(chars):
    if len(chars) == 0:
        return ""
    return build_reverse(chars[1:]) + chars[0]

# Result: 'dcba' (reversed order)
# Trace: (('' + 'd') + 'c') + 'b') + 'a'
```

| Form | Code Pattern | Effect |
|------|-------------|--------|
| A | `current + rec(rest)` | Process head-to-tail |
| B | `rec(rest) + current` | Process tail-to-head |

---

### 2.3 Non-Tail: Multiple Recursive Calls

Functions that make multiple recursive calls and combine results.

### Example: Fibonacci
```python
def fib(n):
    if n <= 1:
        return n
    return fib(n-1) + fib(n-2)  # TWO recursive calls
```

### Example: Binary Tree Traversal
```python
def tree_sum(node):
    if node is None:
        return 0
    return node.value + tree_sum(node.left) + tree_sum(node.right)
```

---

### 2.4 Non-Tail: Collect and Process Results

The function collects all results from recursive calls, then processes them.

### Example: Generate Permutations
```python
def permutations(s):
    if len(s) <= 1:
        return [s]
    
    result = []
    for i in range(len(s)):
        first = s[i]
        rest = s[:i] + s[i+1:]
        
        # Get all sub-permutations FIRST
        sub_perms = permutations(rest)
        
        # THEN process them (work after recursive call)
        for perm in sub_perms:
            result.append(first + perm)
    
    return result
```

---

## Comparison Table

| Type | Work After Call? | Stack Usage | Example |
|------|-----------------|-------------|---------|
| Tail | No | O(1)* | `sum_tail(lst, acc)` |
| Non-Tail (single) | Yes | O(n) | `factorial(n)` |
| Non-Tail (multiple) | Yes | O(2^n) worst | `fib(n)` |
| Non-Tail (collect) | Yes | O(n!) worst | `permutations(s)` |

*With tail-call optimization (not available in Python)

---

## Converting Non-Tail to Tail Recursion

### Before (Non-Tail):
```python
def sum_list(lst):
    if len(lst) == 0:
        return 0
    return lst[0] + sum_list(lst[1:])  # Addition AFTER call
```

### After (Tail):
```python
def sum_list(lst, acc=0):
    if len(lst) == 0:
        return acc
    return sum_list(lst[1:], acc + lst[0])  # Addition BEFORE call
```

**Key insight:** Move the computation into the recursive call's arguments.

---

## Quick Reference

```
Tail Recursion:
    return recursive_call(...)           ← Call is LAST thing

Non-Tail Recursion:
    return value ⊕ recursive_call(...)   ← Work AFTER call
    return recursive_call(...) ⊕ value   ← Work AFTER call
    return rec(...) ⊕ rec(...)           ← Multiple calls + combine
```
