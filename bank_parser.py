#!/usr/bin/env python3
"""
Parser for bank transactions — supports both manually uploaded Excel files
and JSON produced by the Hapoalim scraper.  Provides tagging and
income/expense type-override integration.
"""
import json
import os
import pandas as pd
from datetime import datetime
from typing import List, Dict, Optional


_DIR = os.path.dirname(os.path.abspath(__file__))
BANK_TRANSACTIONS_DIR = os.path.join(_DIR, 'bank_transactions')


class BankTransaction:
    """Bank transaction object"""
    def __init__(self, date, operation, details, reference, debit, credit,
                 balance, value_date, source='excel'):
        self.date = date
        self.operation = operation
        self.details = details
        self.reference = reference
        self.debit = debit if pd.notna(debit) else 0.0
        self.credit = credit if pd.notna(credit) else 0.0
        self.balance = balance if pd.notna(balance) else 0.0
        self.value_date = value_date
        self.source = source

        # Determine transaction type
        self.type = 'expense' if self.debit > 0 else 'income'
        self.amount = self.debit if self.debit > 0 else self.credit

        # Tags (populated by apply_bank_tags_to_transactions)
        self.tags = []
        # Type override (populated by apply_bank_tags_to_transactions)
        self.type_override = None

        # Categorize transaction
        self.category = self._categorize()

    @property
    def effective_type(self):
        """Return type_override if set, otherwise auto-detected type."""
        return self.type_override or self.type

    @property
    def description(self):
        """Combined operation + details for display and dedup."""
        parts = [self.operation or '']
        if self.details and pd.notna(self.details) and str(self.details).strip():
            parts.append(str(self.details).strip())
        return ' - '.join(p for p in parts if p)

    def _categorize(self):
        """Categorize transaction based on operation and details"""
        op = (self.operation or '').lower()
        details = str(self.details).lower() if pd.notna(self.details) else ''

        if any(kw in op for kw in ['משכנתא', 'הלו', 'הלואה']):
            return 'משכנתא'
        if any(kw in op for kw in ['ישראכרט', 'כאל', 'מקס', 'max']):
            return 'כרטיסי אשראי'
        if any(kw in op for kw in ['משכורת', 'salary']):
            return 'משכורות'
        if 'חינוך' in op or 'חינוך' in details:
            return 'משרד החינוך'
        if 'קצבת ילדים' in op:
            return 'קצבת ילדים'
        if 'ביטוח לאומי' in op or 'בטוח לאומי' in op:
            return 'ביטוח לאומי'
        if 'ועד' in op or 'ועד' in details:
            return 'ועד בית'
        if 'משיכה' in op or 'מזומן' in op or 'בנקט' in op:
            return 'משיכות מזומן'
        if 'ני"ע' in op or "ני'ע" in op:
            return 'ניירות ערך'
        if any(kw in op for kw in ['העברה', "העב'", 'bit', 'transfer']):
            return 'העברות'
        if 'החזר' in op and ('מס' in op or 'זכוי' in op or 'עמלה' in op):
            return 'החזרים'
        if 'הפק' in op or 'פקדון' in op:
            return 'הפקדות'
        if 'זיכוי' in op:
            return 'זיכויים'

        return 'הכנסות אחרות' if self.type == 'income' else 'הוצאות אחרות'

    def get_effective_tags(self):
        """Get effective tags with priority: manual tags > auto category"""
        if self.tags:
            return self.tags
        return [self.category]

    def to_dict(self):
        return {
            'date': self.date.strftime('%Y-%m-%d') if isinstance(self.date, datetime) else str(self.date),
            'operation': self.operation,
            'details': self.details if pd.notna(self.details) else '',
            'description': self.description,
            'reference': self.reference if pd.notna(self.reference) else '',
            'debit': float(self.debit),
            'credit': float(self.credit),
            'balance': float(self.balance),
            'type': self.effective_type,
            'original_type': self.type,
            'type_overridden': self.type_override is not None,
            'amount': float(self.amount),
            'category': self.category,
            'tags': self.tags,
            'effective_tags': self.get_effective_tags(),
            'source': self.source,
            'value_date': self.value_date.strftime('%Y-%m-%d') if isinstance(self.value_date, datetime) else str(self.value_date) if pd.notna(self.value_date) else None
        }


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------

def parse_bank_excel(file_path: str) -> List[BankTransaction]:
    """Parse bank transactions from manually uploaded Excel file."""
    df = pd.read_excel(file_path, skiprows=4, header=0)
    df['תאריך'] = pd.to_datetime(df['תאריך'], errors='coerce')
    df['תאריך ערך'] = pd.to_datetime(df['תאריך ערך'], errors='coerce')

    transactions = []
    for _, row in df.iterrows():
        if pd.isna(row['תאריך']):
            continue
        if pd.isna(row['חובה']) and pd.isna(row['זכות']):
            continue

        trans = BankTransaction(
            date=row['תאריך'],
            operation=row['הפעולה'] if pd.notna(row['הפעולה']) else '',
            details=row['פרטים'] if pd.notna(row['פרטים']) else '',
            reference=row['אסמכתא'] if pd.notna(row['אסמכתא']) else '',
            debit=row['חובה'],
            credit=row['זכות'],
            balance=row["יתרה בש''ח"],
            value_date=row['תאריך ערך'],
            source='excel',
        )
        transactions.append(trans)
    return transactions


def parse_bank_json(file_path: str) -> List[BankTransaction]:
    """Parse bank transactions from scraped JSON file."""
    with open(file_path) as f:
        data = json.load(f)

    transactions = []
    for txn in data:
        raw_date = txn.get('date', '')
        try:
            dt = pd.to_datetime(raw_date, utc=True).tz_convert('Asia/Jerusalem').tz_localize(None)
        except Exception:
            try:
                dt = pd.to_datetime(raw_date)
            except Exception:
                continue

        raw_processed = txn.get('processedDate', '')
        try:
            value_date = pd.to_datetime(raw_processed, utc=True).tz_convert('Asia/Jerusalem').tz_localize(None)
        except Exception:
            value_date = None

        charged = txn.get('chargedAmount', 0)
        # israeli-bank-scrapers: positive = income, negative = expense
        if charged < 0:
            debit = abs(charged)
            credit = 0.0
        else:
            debit = 0.0
            credit = charged

        trans = BankTransaction(
            date=dt,
            operation=txn.get('description', ''),
            details=txn.get('memo', ''),
            reference=txn.get('identifier', ''),
            debit=debit,
            credit=credit,
            balance=txn.get('balance', 0.0),
            value_date=value_date,
            source='scraper',
        )
        transactions.append(trans)
    return transactions


# ---------------------------------------------------------------------------
# Main loader with deduplication
# ---------------------------------------------------------------------------

def get_bank_transactions() -> List[BankTransaction]:
    """Load all bank transactions from all sources, deduplicated."""
    all_trans = []

    # 1. Load from scraped JSON files
    if os.path.isdir(BANK_TRANSACTIONS_DIR):
        for fname in os.listdir(BANK_TRANSACTIONS_DIR):
            fpath = os.path.join(BANK_TRANSACTIONS_DIR, fname)
            if fname.endswith('_transactions.json'):
                try:
                    all_trans.extend(parse_bank_json(fpath))
                except Exception:
                    pass
            elif fname.endswith('.xlsx'):
                try:
                    all_trans.extend(parse_bank_excel(fpath))
                except Exception:
                    pass

    # 2. Deduplicate by (date, description, amount)
    seen = set()
    unique = []
    for t in all_trans:
        date_str = t.date.strftime('%Y-%m-%d') if isinstance(t.date, datetime) else str(t.date)
        key = (date_str, t.description, round(t.amount, 2))
        if key not in seen:
            seen.add(key)
            unique.append(t)

    # Sort by date descending
    unique.sort(key=lambda x: x.date if x.date else datetime.min, reverse=True)
    return unique


def apply_bank_tags_to_transactions(transactions: List[BankTransaction], tags_db) -> List[BankTransaction]:
    """Apply saved tags and type overrides to bank transactions."""
    type_overrides = tags_db.get_all_bank_type_overrides()

    for trans in transactions:
        date_str = trans.date.strftime('%Y-%m-%d') if isinstance(trans.date, datetime) else str(trans.date)

        # Apply tags
        tags = tags_db.get_bank_transaction_tags(date_str, trans.description, trans.amount)
        if tags:
            trans.tags = tags

        # Apply type override
        key = (date_str, trans.description, trans.amount)
        if key in type_overrides:
            trans.type_override = type_overrides[key]

    return transactions
