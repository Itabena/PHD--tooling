---
source_file: Information Theory/Derivations/Kraft's inequality.md
---

## Q1 what the inequality bounds
For a binary prefix code with codeword lengths $\ell_i$, what does Kraft's
inequality assert?

- [x] The sum of $2^{-\ell_i}$ over all codewords is at most 1.
- [ ] The sum of $2^{-\ell_i}$ over all codewords equals exactly 1. {misconception: mistakes the inequality for an equality}
- [ ] The sum of the lengths $\ell_i$ is at most the alphabet size. {misconception: confuses codeword length with alphabet size}
- [ ] The longest codeword length is at most $\log_2 n$. {misconception: conflates Kraft's bound with a depth bound}

quote: \sum_{i=1}^{n}2^{-\ell_i}\leq 1.
location: Derivations, Kraft's inequality
bloom: recall

## Q2 the tree argument
Why does each codeword rule out a block of leaves in the depth-$L$ tree?

- [x] A prefix codeword at depth $\ell_i$ owns the whole subtree beneath it, so no other codeword may sit there.
- [ ] Each codeword is itself a leaf at depth $L$, so it removes exactly one leaf. {misconception: forgets non-maximal codewords own a whole subtree, not one leaf}
- [ ] The tree is pruned to remove codewords that share a prefix after the fact. {misconception: treats prefix-freedom as a repair step rather than a standing invariant}
- [ ] Codewords are placed only at even depths, halving the available leaves. {misconception: invents a depth-parity constraint not in the proof}

quote: every codeword $c_i$ corresponds to a node at depth $\ell_i$.
location: Derivations, Kraft's inequality
bloom: apply

## Q3 role of L
What is $L$ in the proof?

- [x] The length of the longest codeword.
- [ ] The number of codewords in the code. {misconception: confuses a length parameter with a count}
- [ ] The depth at which the first collision occurs. {misconception: imports a hash-table intuition that doesn't apply here}
- [ ] The base-2 logarithm of the code size. {misconception: reaches for an entropy-flavored formula instead of the proof's actual definition}

quote: L=\max_i \ell_i
location: Derivations, Kraft's inequality
bloom: analyse

## Q4 disjointness
The subtrees claimed by two different prefix codewords are:

- [x] disjoint, because neither codeword is a prefix of the other.
- [ ] nested, with the shorter codeword's subtree inside the longer one's. {misconception: assumes prefix codes allow nesting, contradicting the prefix-free property}
- [ ] overlapping only at the root of the tree. {misconception: treats the root as shared territory rather than excluded by the first bit}
- [ ] identical when the codewords have the same length. {misconception: mistakes equal length for equal identity}

quote: binary prefix code
location: Derivations, Kraft's inequality
bloom: apply
