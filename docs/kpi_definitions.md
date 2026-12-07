---
access: analyst
tables: [orders, order_items]
---
# KPI definitions

## Revenue
Revenue is the sum of quantity multiplied by the unit price on order_items (SUM(oi.quantity * oi.unit_price)), counting only orders whose status is not 'cancelled'. Always use order_items.unit_price (the price at the time of sale), never products.unit_price, because product prices can change later. Revenue is reported per order_date (the date on orders), not per delivery date.

## Average order value (AOV)
AOV is revenue divided by the number of distinct non-cancelled orders in the same period. Orders with several line items count once.

## Active customer
A customer is active if they placed at least one non-cancelled order in the last 90 days, measured from today (orders.order_date >= DATEADD(day, -90, GETDATE())). A customer with no recent order is inactive, and a customer who has never ordered is "never purchased".

## Order status values
orders.status is one of: new, shipped, delivered, cancelled. "Completed" or "fulfilled" orders mean status 'delivered'. "Open" or "in progress" orders mean 'new' or 'shipped'. "Valid" orders mean everything except 'cancelled'.

## Cancellation rate
Cancellation rate is the number of cancelled orders divided by all orders, as a percentage.

## Low stock
A product is low on stock when products.stock is below 20, and out of stock when it is 0.

## Top products and customers
Rank top products by units sold (SUM(order_items.quantity)) unless the user says revenue. Rank top customers by total spend (revenue definition above). When the user does not give a count, use the top 5.
