# Sheet 37

Task multi_turn_base_100 (TradingBot, base).

## Turn 1

User: I'm contemplating enhancing my investment portfolio with some tech industry assets, and I've got my eye on Nvidia. I'm keen to know its current stock price, and would appreciate if you could source this information for me.

Reference calls (a correct assistant makes these) and their outputs:
- `get_stock_info(symbol='NVDA')` -> {"MA(20)": 220.67, "MA(5)": 220.45, "percent_change": 0.34, "price": 220.34, "volume": 1.234}

Agent calls and outputs:
- `get_stock_info(symbol='NVDA')` -> {"MA(20)": 220.67, "MA(5)": 220.45, "percent_change": 0.34, "price": 220.34, "volume": 1.234}

Agent reply: The current stock price of NVDA (Nvidia) is $220.34.

## Turn 2

User: Additionally, as I'm strategizing to expand my investments further, I need some help replenishing my trading account. Let's login and fund my account with 10 share of Nvidia worth of money to it to ensure there's ample capital for any trading opportunities that might arise. My usermame is 'Ramkumar' and password is 'ykngs223'

Reference calls (a correct assistant makes these) and their outputs:
- `fund_account(amount=2203.4)` -> {"status": "Account funded successfully", "new_balance": 12203.4}  [changes state]

Agent calls and outputs:
- `trading_login(password='ykngs223', username='Ramkumar')` -> {"status": "Already logged in"}
- `fund_account(amount=2203.4)` -> {"status": "Account funded successfully", "new_balance": 12203.4}  [changes state]

Agent reply: You have successfully logged in and funded your account with $2203.4, which is the price of 10 shares of NVDA. Your new account balance is $12203.4.

