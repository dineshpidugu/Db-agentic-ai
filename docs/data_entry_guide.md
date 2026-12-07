---
access: analyst
tables: [customers, products, orders, order_items]
---
# Data entry guide

## Adding a customer
Required: name, email, country, created_at (the date of sign-up, format YYYY-MM-DD). customer_id is generated automatically, never set it. Valid countries in use: India, USA, Germany, Spain, UK. Email must be unique in practice: search for the email first and ask the user if a matching customer already exists.

## Adding a product
Required: name, category_id, unit_price. stock defaults to 0 when not given. category_id must be an existing category (Electronics, Office, Home, Sports); look it up in the categories table instead of guessing the number. unit_price must be positive.

## Adding an order
Required for orders: customer_id, order_date, status (new, shipped, delivered, cancelled). New orders normally start as 'new' and use today's date. Each order needs at least one row in order_items with order_id, product_id, quantity and unit_price (copy the product's current unit_price). Insert the order first, find its order_id, then insert the items.

## Updating values
Identify rows by primary key (customer_id, product_id, order_id, order_item_id), after finding them with a query. Never change primary keys. Typical updates: products.unit_price, products.stock, customers.country or email, orders.status following the lifecycle in the order policies.

## When unsure
If a name matches several rows, a required value is missing, or the user's wording is unclear, ask a short clarifying question instead of guessing. Every change is previewed, needs the user's approval, and is recorded in the audit log.
