---
key: operation.weekly-orders-export
title: Weekly export of the orders
effect: reads
returns:
  - name: The orders of the week
    meaning: The input of the weekly sales report
limits: It runs at 05:00 on Monday, after the copy is refreshed at 04:30
entities: [entity.order]
sources:
  - place: weekly-report-notes.md
    kind: document
    about: [purpose, effect, returns, limits, entities]
unknown:
  - field: through
    question: What makes this export, an extension or an API?
  - field: call
    question: How is the export started by hand, and what is it called?
---

Takes the orders out of shop_reports for the weekly sales report. The report itself does not
connect to the shop.
