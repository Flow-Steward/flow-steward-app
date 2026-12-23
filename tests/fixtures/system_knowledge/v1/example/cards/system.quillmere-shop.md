---
key: system.quillmere-shop
title: Quillmere online shop
environments:
  - name: production
    purpose: Customers place their orders here. Reports never read its database `shop` directly.
    freshness: Live
  - name: shop_reports
    purpose: A copy of the production database with the same tables. Reports read this one.
    freshness: Refreshed every night at 04:30, Vilnius time
dataset: The tables of the database shop_reports
exchanges:
  - system: system.brindle-books
    name: Brindle Books, the accounting system
    what: Every paid order, which becomes an invoice there
    field_here: orders.id
    right_value: The shop for the order, Brindle Books for the invoice
    direction: sends
    how_often: Once an hour
looked_after_by: The online shop team. Changes go live on Wednesdays
sources:
  - place: README.md
    kind: document
    about: [purpose, environments, dataset, exchanges, looked_after_by]
unknown:
  - field: connection
    question: What is the connection to shop_reports called in Flow Steward, and does it only read?
  - field: exchanges
    question: Which field of Brindle Books holds the number of the order?
---

The shop sells the same range as the three stores of Quillmere. Customers place an order, pay by
card or on account, and the warehouse ships it.

The shop does not store invoices: every paid order goes to the accounting system once an hour.
