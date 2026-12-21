---
id: demo_q03
domain: demo_sample
source: DEMO2026
answer: A
primary_syllabus: 3.1.complexity
syllabus:
  - 3.1.complexity
subject: computer_science
difficulty: hard
format:
  - table
  - mcq
---

The table compares the worst-case time complexity of two lookup strategies on a collection of $n$ items:

| Strategy | Precondition | Worst-case lookup |
| --- | --- | --- |
| Linear scan | None | $O(n)$ |
| Binary search | Sorted array | $O(\log_2 n)$ |

For $n = 1{,}024$, what is the ratio of the maximum number of comparisons in a linear scan to the maximum number of comparisons in a binary search (using $\lceil \log_2 n \rceil + 1$ as the upper bound)?

- **A** $1024 / 11 \approx 93.1$
- **B** $1024 / 10 = 102.4$
- **C** $1024 / 32 = 32.0$
- **D** $1024 / 100 = 10.24$

## Examiner's Report

Since $2^{10} = 1{,}024$, $\lceil \log_2 1{,}024 \rceil + 1 = 11$. Dividing the linear worst case ($1{,}024$) by $11$ gives approximately $93.1$ (option **A**).
