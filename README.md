# BudgetApp

A personal budget tracking web app for Israeli bank accounts and credit cards. Scrapes transactions from Isracard, Cal, Max, and Bank Hapoalim, then displays them in an interactive dashboard with tagging, filtering, tracking, and email reports.

![Hebrew RTL interface with charts, filters, and transaction tagging](https://img.shields.io/badge/lang-Hebrew%20RTL-blue) ![Python](https://img.shields.io/badge/python-3.9+-green) ![Flask](https://img.shields.io/badge/flask-web-orange)

## Features

- **Multi-provider scraping** - Automatically fetches transactions from Isracard, Cal, Max, and Bank Hapoalim using [israeli-bank-scrapers](https://github.com/eshaham/israeli-bank-scrapers)
- **Credit card dashboard** - View all credit card transactions with filtering by month and tags
- **Bank account view** - Income vs. expenses breakdown with category charts
- **Multi-tag system** - Tag transactions and merchants with multiple tags; tags auto-apply to future transactions from the same merchant
- **Expense tracking** - Mark specific transactions as "tracked" to monitor recurring/important expenses separately
- **Manual expenses** - Add non-credit expenses (cash, transfers, etc.)
- **Installment detection** - Automatically parses installment info (e.g., "payment 3 of 12")
- **Email reports** - Generate and send HTML email reports with charts via Gmail
- **Hebrew RTL interface** - Fully right-to-left Hebrew UI

## Quick Start

### 1. Clone and install

```bash
git clone https://github.com/YOUR_USERNAME/budget-app.git
cd budget-app

# Python dependencies
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Node.js dependencies (for scraping)
cd scrapers
npm install
cd ..
```

### 2. Generate sample data (optional)

To try the app with fake data before connecting your real accounts:

```bash
python3 generate_sample_data.py
```

This creates 3 months of sample credit card files and 6 months of bank transactions.

### 3. Start the app

```bash
python3 app.py
```

Open http://localhost:5001 in your browser.

## Connecting Real Accounts

### Set up credentials

```bash
cp credentials.example.json credentials.json
chmod 600 credentials.json
```

Edit `credentials.json` with your details:

```json
{
  "isracard": {
    "id": "YOUR_9_DIGIT_ISRAELI_ID",
    "password": "YOUR_ISRACARD_PASSWORD",
    "card6Digits": "LAST_6_DIGITS_OF_CARD",
    "billing_start_day": 10
  },
  "cal": {
    "username": "YOUR_CAL_USERNAME_OR_ID",
    "password": "YOUR_CAL_PASSWORD",
    "billing_start_day": 10
  },
  "max": {
    "username": "YOUR_MAX_USERNAME_OR_EMAIL",
    "password": "YOUR_MAX_PASSWORD",
    "billing_start_day": 10
  },
  "hapoalim": {
    "userCode": "YOUR_HAPOALIM_USER_CODE",
    "password": "YOUR_HAPOALIM_PASSWORD"
  }
}
```

You only need to fill in the providers you use. Leave others as-is.

**`billing_start_day`** is the day of the month when your billing cycle starts (default: 10). For example, if your billing runs from the 10th to the 9th, use `10`. Adjust per card if your cycle differs.

### Scrape transactions

Once credentials are set, use the "Refresh" button in the app's UI to scrape transactions. The app will:

1. Launch a headless browser (or visible browser for Hapoalim)
2. Log in to your bank/credit card site
3. Download transactions for the selected month
4. Save them as Excel files in `credit_files/month=YYYY-MM/`

**OTP/SMS:** Bank Hapoalim requires OTP. The app will prompt you to enter the code when needed.

## Email Reports

To enable email reports:

1. Create a [Gmail App Password](https://support.google.com/accounts/answer/185833)
2. Set environment variables before starting the app:

```bash
export SMTP_USER="your-email@gmail.com"
export SMTP_PASSWORD="your-app-password"
```

Or copy and edit the example startup script:

```bash
cp start_app.example.sh start_app.sh
# Edit start_app.sh with your email and password
./start_app.sh
```

3. Set `EMAIL_ENABLED = True` in `app.py`

## Project Structure

```
budget-app/
├── app.py                      # Flask web app (routes + API)
├── parsers.py                  # Credit card Excel parsers (Isracard, Max, Cal)
├── bank_parser.py              # Bank transaction parser (Excel + JSON)
├── tags_db.py                  # SQLite tag management (multi-tag system)
├── refresh_engine.py           # Scraping orchestration engine
├── generate_sample_data.py     # Sample data generator for demo
├── requirements.txt            # Python dependencies
├── credentials.example.json    # Credential template
├── start_app.example.sh        # Startup script template (copy to start_app.sh)
├── templates/
│   └── index.html              # Main dashboard (single-page app)
├── scrapers/
│   ├── scraper.js              # Node.js scraper (israeli-bank-scrapers)
│   └── package.json            # Node dependencies
├── sample_data/                # Pre-built sample data (fake, safe to commit)
├── credit_files/               # Credit card Excel files (by month)
│   └── month=YYYY-MM/          # One folder per billing month
├── bank_transactions/          # Bank transaction JSON files
└── data/
    └── tags.db                 # SQLite database (auto-created)
```

## How It Works

### Data Flow

1. **Scraping**: `refresh_engine.py` spawns `scrapers/scraper.js` as a subprocess, which uses `israeli-bank-scrapers` to fetch transactions
2. **Storage**: Credit card data is saved as Excel files in `credit_files/month=YYYY-MM/`; bank data as JSON in `bank_transactions/`
3. **Parsing**: `parsers.py` auto-detects file format (Isracard/Max/Cal) based on filename patterns
4. **Tagging**: `tags_db.py` manages a SQLite database with merchant-level and transaction-level tags
5. **Display**: `app.py` serves the Flask web app; `templates/index.html` is the single-page dashboard

### File Format Detection

The parser auto-detects credit card provider by filename:
- **Isracard**: Files starting with digits (e.g., `0919_01_2025.xlsx`) or `isracart_scraped_*`
- **Max**: Files starting with `transaction-details_export_*` or `max_*`
- **Cal**: Files containing `_cal` in name, `cal_scraped_*`, or Hebrew filenames

### Tagging Priority

1. **Transaction tags** (highest) - One-time tags for a specific transaction
2. **Merchant tags** (medium) - Auto-applied to all transactions from that merchant
3. **Category** (lowest) - Original category from the credit card provider

## Requirements

- Python 3.9+
- Node.js 16+ (for scraping only)
- macOS / Linux (Windows may work but untested)

## Security Notes

- `credentials.json` contains your bank passwords - **never commit it to git**
- The `.gitignore` is configured to exclude credentials and personal data
- All data stays local on your machine
- The scraper runs locally via Puppeteer (no third-party services)
- Consider using `chmod 600 credentials.json` to restrict file permissions

## License

MIT
