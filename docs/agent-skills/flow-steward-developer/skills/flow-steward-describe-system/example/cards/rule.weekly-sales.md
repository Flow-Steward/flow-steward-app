---
key: rule.weekly-sales
title: Weekly sales
unit: Euro cents, turned into euros only in the finished total
exclusions: |
  Orders of customer number 1, which are test orders.
  An unknown status stops the count with an error, so that no order is left out silently.
time_zone: The week is decided by paid_at, not by placed_at
example:
  given: |
    Order A, paid on Sunday, total_gross 12100.
    Order B, placed on Sunday and paid on Monday, total_gross 5000.
    Order C of customer number 1, paid on Sunday, total_gross 9900.
  answer: "12100 cents in the week that ends on that Sunday"
calculation: The sum of total_gross. Rounding every order makes the total differ from accounting.
entities: [entity.order, entity.customer]
sources:
  - place: weekly-report-notes.md
    kind: document
    about: [definition, unit, exclusions, time_zone, example]
unknown:
  - field: time_zone
    question: In which time zone does a week start? Only the refresh time is known to be Vilnius time.
  - field: calculation
    question: Is the total counted with VAT and the delivery fee? The notes do not say which amount.
  - field: exclusions
    question: Are cancelled and returned orders left out of the weekly sales?
  - field: entities
    question: Does the weekly report use anything besides orders and their customers?
---

The amount of all orders whose money arrived in the week.
