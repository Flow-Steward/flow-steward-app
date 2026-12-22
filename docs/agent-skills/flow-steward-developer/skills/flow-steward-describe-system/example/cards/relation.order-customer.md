---
key: relation.order-customer
title: An order belongs to a customer
from: entity.order
to: entity.customer
fields:
  - from_field: customer_id
    to_field: id
multiplicity: many to one
double_counting: >
  Joining the customer to its orders repeats the customer once for every order. Count customers
  with a distinct customer_id.
sources:
  - place: schema.sql, the reference orders.customer_id
    kind: schema
    about: [meaning, from, to, fields, multiplicity, double_counting]
---

Every order has exactly one customer. A customer may have many orders, or none.
