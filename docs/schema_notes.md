---
access: all
split_by_table: true
---
# Table notes

## categories
Product groups: Electronics, Office, Home, Sports. products.category_id points here; the group name is categories.name.

## products
The catalogue. unit_price is the current list price. stock is units on hand. Join to categories on category_id for the category name. A product that was never sold has no rows in order_items.

## customers
One row per customer. country is the shipping country. created_at is the sign-up date, not an order date. A customer's orders are in orders.customer_id.

## orders
One row per order (header). status is new, shipped, delivered or cancelled. order_date is the order date. Totals are not stored here: compute them from order_items.

## order_items
Line items of an order, one row per product. quantity times unit_price is the line total. unit_price is the price at the time of sale. Join to orders on order_id and to products on product_id.

## audit_log
Record of every insert or update made through the chatbot: who (actor), when (at), what (action, table_name) and the values (detail, JSON). Read-only, for admins.
