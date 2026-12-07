---
access: all
---
# Order policies

## Order lifecycle
Every order starts as 'new'. When it leaves the warehouse it becomes 'shipped', and when the customer receives it, 'delivered'. An order can be moved to 'cancelled' from 'new' or 'shipped'. A 'delivered' order is final and is not changed back; refunds are handled outside this database.

## Cancellations
Customers may cancel while the order is 'new' at no cost. Once an order is 'shipped' it can still be cancelled, but it is treated as a return when the goods arrive back. Cancelled orders keep their rows and line items for reporting; they are excluded from revenue.

## Shipping and delivery
Standard delivery targets 3 to 7 working days after the order date for India, and 5 to 10 working days for the USA, Germany, Spain and the UK. Orders still 'new' more than 3 days after order_date should be reviewed as delayed.

## Returns
Returned goods are accepted within 30 days of delivery when unused. The order status stays 'delivered'; the return is recorded in the finance system, not here.

## Pricing and stock
Prices are in the shop's base currency with two decimals. Stock is reduced by the warehouse system; the chatbot may correct products.stock for a stock take, with approval.
