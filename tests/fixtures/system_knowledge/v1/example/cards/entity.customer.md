---
key: entity.customer
title: Customer
stored_in: shop_reports, table customers
key_fields:
  - field: id
    meaning: The number of the customer
  - field: kind
    meaning: trade is a company that buys as a business, retail is a private person
  - field: company_name
    meaning: The name of the company. Empty for a retail customer
  - field: blocked
    meaning: The customer is blocked
    type: true or false
not_applicable: [statuses]
watch_out: Customer number 1 is used for test orders.
sources:
  - place: schema.sql, table customers
    kind: schema
    about: [meaning, stored_in, key_fields]
  - place: README.md
    kind: document
    about: [stored_in, watch_out]
unknown:
  - field: key_fields
    question: What does a blocked customer still see and do in the shop?
---

A person or a company with an account in the online shop.
