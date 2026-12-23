# Link Cards by What the Data Shows

Which screw is mostly used with a board, which walks people choose on tours for older
guests, what is bought together: nobody writes such links, they follow from orders, jobs or
bookings. A saved query counts them, and the `knowledge_base` step stores the result as
links between cards.

```text
schedule → dataset_query (all cases) → dataset_query (pairs) → save_links → stop_success
```

## 1. Ask before you build

1. **What is one case?** One order, one tour, one finished piece. A pair counts once per case.
2. **How many cases are enough?** Propose five. A rarer pair is chance, and it can show what
   one single customer did.
3. **Variants together or apart?** The length of a screw matters, so count every size. The
   colour of a paint mostly does not: count the product. Then the cards must be per product
   too.
4. **Which period?** The last one or two years, unless the business is seasonal.
5. **Which column holds the key of the card?** The query returns card keys, the same as in
   the base. `knowledge_list` shows them.

The orders stay in the database. Do not load them as cards: they are personal data of
customers, and everybody who may read the base could read them. Only pairs of cards are stored.

## 2. Two queries

The strength says how much more often a pair comes than by chance. A plain count puts the
most popular card first for every other card. Chance needs the number of all cases, so the
first query reads only that:

```sql
SELECT count(DISTINCT order_id) AS all_cases
  FROM order_lines
 WHERE ordered_on >= :first_day
```

The second one counts the pairs, with the same `WHERE`. A subquery is refused, and none is
needed: the pair of a card with itself has all cases of that card, and the window takes them
from there.

```sql
SELECT a.product_code AS first_key, b.product_code AS other_key,
       count(DISTINCT a.order_id) AS cases,
       round(CAST(count(DISTINCT a.order_id) * :all_cases AS numeric)
             / (max(count(DISTINCT a.order_id)) OVER (PARTITION BY a.product_code)
                * max(count(DISTINCT a.order_id)) OVER (PARTITION BY b.product_code)), 2) AS strength
  FROM order_lines a
  JOIN order_lines b ON b.order_id = a.order_id AND b.product_code >= a.product_code
 WHERE a.ordered_on >= :first_day
 GROUP BY a.product_code, b.product_code
HAVING count(DISTINCT a.order_id) >= 5
 ORDER BY first_key, strength DESC
```

- `:all_cases` is an integer parameter of the second query; the step passes
  `state.total.rows.0.all_cases`.
- 1 is chance, 3 is three times as often. The step leaves out weak pairs and the pairs of a card
  with itself, so the query must keep them.
- Two different groups, boards on the left and screws on the right: replace the last condition of
  the join by `(b.code = a.code OR (a.part = 'board' AND b.part = 'screw'))`.
- Show the user the ten strongest pairs by the titles of the cards, without a card with itself, and
  ask whether they make sense, before the queries are approved.

## 3. The step

`knowledge_base` with `action: save_links`:

- `base_ids`: the base of the first card, and the base of the other card when it is another
  one. An administrator allows the first to be updated by workflows, the second to be read.
- `link_kind`: the name of the kind. `knowledge_get(base_id)` lists them. When none says
  what the pairs mean, an administrator adds one on the page **Kinds of links** first.
- `links`: the whole result of the query, such as `state.pairs`, not its rows, so that a cut
  answer is noticed.
- `link`: `{from: first_key, to: other_key, strength: strength, cases: cases}`.
- `min_strength: 1.2` leaves out what is hardly more than chance.

The new links replace all links this workflow counted before for the same kind and bases.
For two calculations of one kind use two workflows. The links people wrote are never touched,
and no card gets a new version. A card keeps its 20 strongest links; pairs with a key that
no card has are skipped and counted. An empty, cut or broken answer stops the run and changes
nothing.

A query returns at most 1,000 rows. When there are more pairs, ask for more cases first: ten
instead of five. Still more: ask the administrator of the database for a view with the pairs
and a number `n` for each, read it in parts with `WHERE n > :after ORDER BY n LIMIT 500` as in "A
long source" of [filling-a-knowledge-base.md](filling-a-knowledge-base.md), `collect` every whole
result in a list with `mode: append`, and give that list to `links`. One set holds 50,000 links.

A counted link shows on both cards with the number of cases and the time of the calculation,
in `knowledge_get` under `computed_relations`, and in a list with `linked_to`. Ordinary search does
not follow it: a question about a paint should not bring brushes.
