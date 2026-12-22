# Link Cards by What the Data Shows

Which screw is mostly used with a board, which walks people choose on tours for older
guests, what is bought together: nobody writes such links, they follow from orders, jobs or
bookings. A saved query counts them, and the `knowledge_base` step stores the result as
links between cards.

```text
schedule → dataset_query → save_links → stop_success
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
customers, and every employee could read them. Only pairs of cards are stored.

## 2. The query

The strength says how much more often a pair comes than by chance. A plain count puts the
most popular card first for every other card. One row per case and card first, then:

```sql
WITH used AS (
  SELECT DISTINCT order_id, product_code FROM order_lines
),
cases AS (SELECT count(DISTINCT order_id)::numeric AS n FROM used),
single AS (SELECT product_code, count(*)::numeric AS n FROM used GROUP BY product_code)
SELECT a.product_code AS first_key, b.product_code AS other_key,
       count(*) AS cases,
       round(count(*) * (SELECT n FROM cases) / (sa.n * sb.n), 2) AS strength
  FROM used a
  JOIN used b ON b.order_id = a.order_id AND b.product_code <> a.product_code
  JOIN single sa ON sa.product_code = a.product_code
  JOIN single sb ON sb.product_code = b.product_code
 GROUP BY a.product_code, b.product_code, sa.n, sb.n
HAVING count(*) >= 5
 ORDER BY first_key, strength DESC
```

- 1 is chance, 3 is three times as often. Leave out what is not above 1.2 or so.
- Narrow `a` and `b` to the two groups when only one direction makes sense: boards on the
  left, screws on the right.
- When both sides are the same type and the kind of link reads the same from both cards,
  keep `b.product_code > a.product_code`: one row per pair is enough.
- Show the user the ten strongest rows by the titles of the cards, and ask whether they make
  sense, before the query is approved.

## 3. The step

`knowledge_base` with `action: save_links`:

- `base_ids`: the base of the first card, and the base of the other card when it is another
  one. An administrator allows the first to be updated by workflows, the second to be read.
- `link_kind`: the name of the kind. `knowledge_get(base_id)` lists them. When none says
  what the pairs mean, an administrator adds one on the page **Kinds of links** first.
- `links`: the whole result of the query, such as `state.pairs`, not its rows, so that a cut
  answer is noticed.
- `link`: `{from: first_key, to: other_key, strength: strength, cases: cases}`.

The new links replace all links this workflow counted before for the same kind and bases.
For two calculations of one kind use two workflows. The links people wrote are never touched,
and no card gets a new version. A card keeps its 20 strongest links; pairs with a key that
no card has are skipped and counted. An empty, cut or broken answer stops the run and changes
nothing.

A query returns at most 1,000 rows by default. When there are more pairs, number them in the
query (`row_number() OVER (ORDER BY first_key, other_key) AS n`), read them in parts with
`WHERE n > :after ORDER BY n LIMIT 500` as in "A long source" of
[filling-a-knowledge-base.md](filling-a-knowledge-base.md), `collect` every whole result in a list with
`mode: append`, and give that list to `links`. One set holds 50,000 links.

A counted link shows on both cards with the number of cases and the time of the calculation,
in `knowledge_get` under `computed_relations`, and in a list with `linked_to`. Ordinary search does
not follow it: a question about a paint should not bring brushes.
