---
key: operation.weekly-orders-export
title: Weekly export of the orders
effect: reads
inputs: Nothing. It runs at 05:00 on Monday, after the copy is refreshed at 04:30
returns: The orders of the week, which are the input of the weekly sales report
entities: [entity.order]
sources:
  - place: weekly-report-notes.md
    kind: document
    about: [purpose, effect, inputs, returns, entities]
unknown:
  - field: through
    question: What makes this export, an extension or an API?
  - field: call
    question: How is the export started by hand, and what is it called?
---

Takes the orders out of shop_reports for the weekly sales report. The report itself does not
connect to the shop.
