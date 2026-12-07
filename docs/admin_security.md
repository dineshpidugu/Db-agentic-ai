---
access: admin
tables: [audit_log]
---
# Admin and security notes

## Roles
viewer can read products and categories only. analyst can read products, categories, customers, orders and order_items, and may insert or update products, customers, orders and order_items. admin can read every table and write every table except audit_log.

## Audit log
Every insert or update made through the chatbot is written to audit_log with the actor (role and user id), the action, the table and the values. The audit log cannot be written through the chatbot. To review recent activity, query audit_log ordered by at descending.

## Safety rules
The chatbot never deletes rows. Updates may touch at most 20 rows at once and must name the rows by condition (normally the primary key). Every write is previewed and needs the user's approval first.
