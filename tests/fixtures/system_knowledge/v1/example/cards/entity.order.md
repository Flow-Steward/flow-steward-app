---
key: entity.order
title: Order
stored_in: shop_reports, table orders
key_fields:
  - field: id
    meaning: The number of the order
    type: bigint
  - field: customer_id
    meaning: Who ordered
  - field: placed_at
    meaning: When the customer placed the order
    type: Time with a time zone
  - field: paid_at
    meaning: When the money arrived. Empty until then. For an order on account it is the time of the credit check
    type: Time with a time zone
  - field: total_gross
    meaning: The total with VAT and with the delivery fee
    type: Euro cents
  - field: vat
    meaning: The VAT inside total_gross
    type: Euro cents
  - field: delivery_net
    meaning: The delivery fee without VAT
    type: Euro cents
statuses:
  - value: 10
    meaning: New. Placed, not paid
    field: status
  - value: 20
    meaning: Paid, not shipped yet. An order on account gets it when the credit check passes
    field: status
  - value: 30
    meaning: Shipped. Handed to the carrier
    field: status
  - value: 40
    meaning: Cancelled before shipping. The money goes back
    field: status
  - value: 50
    meaning: Returned after shipping, also when only a part came back
    field: status
watch_out: |
  Orders of customer number 1 are test orders. They stay in the database.
  Status 50 hides partial returns: the lines that came back are not marked.
sources:
  - place: schema.sql, table orders
    kind: schema
    about: [meaning, stored_in, key_fields]
  - place: statuses.md
    kind: document
    about: [key_fields, statuses, watch_out]
  - place: README.md
    kind: document
    about: [stored_in, watch_out]
---

One order of one customer in the online shop. Orders of the three stores are not here.
