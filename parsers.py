#!/usr/bin/env python3
"""
Parsers for different credit card file formats
"""
import pandas as pd
import re
from datetime import datetime
from typing import List, Dict, Tuple, Optional


def parse_installment_info(notes: str) -> Tuple[Optional[int], Optional[int]]:
    """
    Parse installment information from notes field
    Returns: (current_payment, total_payments) or (None, None)

    Examples:
    - "תשלום 3 מתוך 12" -> (3, 12)
    - "תשלום 2 מתוך 2" -> (2, 2)
    """
    if not notes or pd.isna(notes):
        return None, None

    # Pattern: תשלום X מתוך Y
    pattern = r'תשלום\s*(\d+)\s*מתוך\s*(\d+)'
    match = re.search(pattern, str(notes))

    if match:
        return int(match.group(1)), int(match.group(2))

    return None, None


class Transaction:
    """Unified transaction object"""
    def __init__(self, date, merchant, amount, currency, category=None,
                 transaction_type=None, notes=None, card_provider=None, tags=None,
                 total_amount=None, current_payment=None, total_payments=None,
                 monthly_charge=None, billing_month=None,
                 is_manual=False, manual_id=None):
        self.date = date
        self.merchant = merchant
        self.amount = amount  # For display purposes (usually monthly_charge if installment, else total_amount)
        self.currency = currency
        self.category = category  # Original category from source
        self.transaction_type = transaction_type
        self.notes = notes
        self.card_provider = card_provider
        self.tags = tags if tags else []  # List of manual/saved tags (higher priority than category)

        # Installment information
        self.total_amount = total_amount  # סכום עסקה - total purchase amount
        self.current_payment = current_payment  # Current payment number (e.g., 3)
        self.total_payments = total_payments  # Total number of payments (e.g., 12)
        self.monthly_charge = monthly_charge  # סכום חיוב - this month's charge
        self.billing_month = billing_month  # מועד החיוב - billing month from folder (YYYY-MM)
        self.is_manual = is_manual
        self.manual_id = manual_id

    def is_installment(self):
        """Check if this is an installment transaction"""
        return (self.total_payments is not None and self.total_payments > 1) or \
               (self.total_amount is not None and self.monthly_charge is not None and
                abs(self.total_amount - self.monthly_charge) > 0.01)

    def get_effective_tags(self):
        """Get the effective tags with priority: manual tags > category"""
        if self.tags:
            return self.tags
        elif self.category:
            return [self.category]
        else:
            return []

    def to_dict(self):
        return {
            'date': self.date.strftime('%Y-%m-%d') if self.date else None,
            'merchant': self.merchant,
            'amount': self.amount,
            'currency': self.currency,
            'category': self.category,
            'tags': self.tags,
            'effective_tags': self.get_effective_tags(),
            'transaction_type': self.transaction_type,
            'notes': self.notes,
            'card_provider': self.card_provider,
            'is_installment': self.is_installment(),
            'total_amount': self.total_amount,
            'current_payment': self.current_payment,
            'total_payments': self.total_payments,
            'monthly_charge': self.monthly_charge,
            'billing_month': self.billing_month,
            'is_tracked': getattr(self, 'is_tracked', False),
            'is_manual': self.is_manual,
            'manual_id': self.manual_id,
        }


class IsracardParser:
    """Parser for Isracard Excel files (format: dddd_mm_yyyy.xlsx)"""

    @staticmethod
    def parse(file_path: str, billing_month: str = None) -> List[Transaction]:
        df = pd.read_excel(file_path, header=None)

        # Find ALL header rows (files may have multiple sections: pending + billed)
        header_rows = []
        for i, row in df.iterrows():
            if 'תאריך רכישה' in str(row.values):
                header_rows.append(i)

        if not header_rows:
            raise ValueError("Could not find header row in Isracard file")

        transactions = []

        for section_idx, header_row in enumerate(header_rows):
            # Limit rows to this section only (stop before next header)
            if section_idx + 1 < len(header_rows):
                nrows = header_rows[section_idx + 1] - header_row - 1
            else:
                nrows = None

            df_section = pd.read_excel(file_path, header=header_row, nrows=nrows)
            has_charge_col = 'סכום חיוב' in df_section.columns

            for _, row in df_section.iterrows():
                try:
                    date_str = str(row['תאריך רכישה'])
                    if pd.notna(date_str) and date_str not in ['nan', 'None']:
                        # Parse date (format: DD.MM.YY)
                        date = pd.to_datetime(date_str, format='%d.%m.%y', errors='coerce')

                        # Skip if date is invalid
                        if pd.isna(date):
                            continue

                        merchant = str(row['שם בית עסק'])
                        if merchant in ['nan', 'None', '']:
                            continue

                        total_amount = float(str(row['סכום עסקה']).replace(',', '')) if pd.notna(row['סכום עסקה']) else None
                        monthly_charge = None
                        if has_charge_col:
                            monthly_charge = float(str(row['סכום חיוב']).replace(',', '')) if pd.notna(row['סכום חיוב']) else None

                        if has_charge_col:
                            currency_col = 'מטבע חיוב' if 'מטבע חיוב' in df_section.columns else 'מטבע עסקה'
                        else:
                            currency_col = 'מטבע עסקה'
                        currency = str(row[currency_col]) if currency_col in df_section.columns and pd.notna(row[currency_col]) else '₪'

                        notes_col = 'פירוט נוסף'
                        notes = str(row[notes_col]) if notes_col in df_section.columns and pd.notna(row[notes_col]) else None

                        # Parse installment info from notes
                        current_payment, total_payments = parse_installment_info(notes)

                        transaction = Transaction(
                            date=date,
                            merchant=merchant,
                            amount=monthly_charge if monthly_charge is not None else total_amount,
                            currency=currency,
                            notes=notes,
                            card_provider='Isracard',
                            total_amount=total_amount,
                            monthly_charge=monthly_charge,
                            current_payment=current_payment,
                            total_payments=total_payments,
                            billing_month=billing_month
                        )
                        transactions.append(transaction)
                except Exception as e:
                    # Skip rows that can't be parsed
                    continue

        return transactions


class MaxParser:
    """Parser for Max Excel files (format: transaction-details_export_*.xlsx)"""

    @staticmethod
    def parse(file_path: str, billing_month: str = None) -> List[Transaction]:
        df = pd.read_excel(file_path, header=None)

        # Find header row (should be around row 3)
        header_row = None
        for i, row in df.iterrows():
            if 'תאריך עסקה' in str(row.values):
                header_row = i
                break

        if header_row is None:
            raise ValueError("Could not find header row in Max file")

        # Read data starting from header
        df = pd.read_excel(file_path, header=header_row)

        transactions = []
        for _, row in df.iterrows():
            try:
                date_str = str(row['תאריך עסקה'])
                if pd.notna(date_str) and date_str not in ['nan', 'None']:
                    # Parse date (format: DD-MM-YYYY)
                    date = pd.to_datetime(date_str, format='%d-%m-%Y', errors='coerce')

                    # Skip if date is invalid
                    if pd.isna(date):
                        continue

                    merchant = str(row['שם בית העסק'])
                    if merchant in ['nan', 'None', '']:
                        continue

                    # Get both original transaction amount and monthly charge
                    total_amount = float(row['סכום עסקה מקורי']) if pd.notna(row['סכום עסקה מקורי']) else None
                    monthly_charge = float(row['סכום חיוב']) if pd.notna(row['סכום חיוב']) else None

                    currency = str(row['מטבע חיוב'])
                    category = str(row['קטגוריה']) if pd.notna(row['קטגוריה']) else None
                    transaction_type = str(row['סוג עסקה']) if pd.notna(row['סוג עסקה']) else None
                    notes = str(row['הערות']) if pd.notna(row['הערות']) else None

                    # Parse installment info from notes
                    current_payment, total_payments = parse_installment_info(notes)

                    transaction = Transaction(
                        date=date,
                        merchant=merchant,
                        amount=monthly_charge if monthly_charge else total_amount,
                        currency=currency,
                        category=category,
                        transaction_type=transaction_type,
                        notes=notes,
                        card_provider='Max',
                        total_amount=total_amount,
                        monthly_charge=monthly_charge,
                        current_payment=current_payment,
                        total_payments=total_payments,
                        billing_month=billing_month
                    )
                    transactions.append(transaction)
            except Exception as e:
                # Skip rows that can't be parsed
                continue

        return transactions


class CalParser:
    """Parser for Cal Excel files (Hebrew filenames with card details)"""

    @staticmethod
    def parse(file_path: str, billing_month: str = None) -> List[Transaction]:
        df = pd.read_excel(file_path, header=None)

        # Find header row (should be around row 3)
        header_row = None
        for i, row in df.iterrows():
            if 'תאריך' in str(row.values) and 'עסקה' in str(row.values):
                header_row = i
                break

        if header_row is None:
            raise ValueError("Could not find header row in Cal file")

        # Read data starting from header
        df = pd.read_excel(file_path, header=header_row)

        # Get the actual column name for date (might be "תאריך\nעסקה")
        date_col = [col for col in df.columns if 'תאריך' in str(col)][0]

        trans_amount_col = [col for col in df.columns if 'סכום' in str(col) and 'עסקה' in str(col)][0]
        charge_amount_col = [col for col in df.columns if 'סכום' in str(col) and 'חיוב' in str(col)][0]
        type_col = [col for col in df.columns if 'סוג' in str(col) and 'עסקה' in str(col)][0]

        # If the charge column has any real values, only use it (skip rows with NaN charge).
        # If the entire charge column is NaN (e.g. pending-only file), fall back to trans amount.
        charge_col_has_data = df[charge_amount_col].notna().any()

        transactions = []
        for _, row in df.iterrows():
            try:
                date_val = row[date_col]
                if pd.notna(date_val):
                    # Date is already in datetime format
                    date = pd.to_datetime(date_val)

                    # Skip if date is invalid
                    if pd.isna(date):
                        continue

                    merchant = str(row['שם בית עסק'])
                    if merchant in ['nan', 'None', '']:
                        continue

                    total_amount = float(row[trans_amount_col]) if pd.notna(row[trans_amount_col]) else None
                    monthly_charge = float(row[charge_amount_col]) if pd.notna(row[charge_amount_col]) else None

                    if charge_col_has_data:
                        # Billing file: use סכום חיוב; skip rows where it's absent
                        if monthly_charge is None:
                            continue
                        amount = monthly_charge
                    else:
                        # Pending-only file: no סכום חיוב values, fall back to סכום עסקה
                        amount = total_amount

                    currency = '₪'  # Cal is typically in ILS

                    transaction_type = str(row[type_col]) if pd.notna(row[type_col]) else None

                    # Get category (ענף)
                    category = str(row['ענף']) if 'ענף' in df.columns and pd.notna(row['ענף']) else None

                    notes = str(row['הערות']) if 'הערות' in df.columns and pd.notna(row['הערות']) else None

                    # Parse installment info from notes
                    current_payment, total_payments = parse_installment_info(notes)

                    transaction = Transaction(
                        date=date,
                        merchant=merchant,
                        amount=amount,
                        currency=currency,
                        category=category,
                        transaction_type=transaction_type,
                        notes=notes,
                        card_provider='Cal',
                        total_amount=total_amount,
                        monthly_charge=monthly_charge,
                        current_payment=current_payment,
                        total_payments=total_payments,
                        billing_month=billing_month
                    )
                    transactions.append(transaction)
            except Exception as e:
                # Skip rows that can't be parsed
                continue

        return transactions


def apply_tags_to_transactions(transactions: List[Transaction], tags_db) -> List[Transaction]:
    """
    Apply saved tags to transactions with priority:
    1. One-time transaction tags (highest priority)
    2. Merchant tags (medium priority)
    3. Default category from source (lowest priority - already set)
    """
    for trans in transactions:
        tags = []

        # Check for one-time transaction tags first
        date_str = trans.date.strftime('%Y-%m-%d') if trans.date else None
        if date_str:
            trans_tags = tags_db.get_transaction_tags(date_str, trans.merchant, trans.amount)
            if trans_tags:
                tags.extend(trans_tags)

        # If no transaction-specific tags, check for merchant tags
        if not tags:
            merchant_tags = tags_db.get_merchant_tags(trans.merchant)
            if merchant_tags:
                tags.extend(merchant_tags)

        # If we have any tags, use them (otherwise category will be used via get_effective_tags)
        if tags:
            trans.tags = tags

    return transactions


def apply_tracking_to_transactions(transactions: List[Transaction], tags_db) -> List[Transaction]:
    """
    Apply tracking status to transactions with priority:
    1. Transaction-level tracking (highest priority)
    2. Merchant-level tracking (medium priority)
    3. Default is False (not tracked)
    """
    for trans in transactions:
        date_str = trans.date.strftime('%Y-%m-%d') if trans.date else None

        # Default is not tracked
        is_tracked = False

        if date_str:
            # Check transaction-level tracking first
            trans_tracking = tags_db.get_transaction_tracking(date_str, trans.merchant, trans.amount)
            if trans_tracking is not None:
                is_tracked = trans_tracking
            else:
                # Check merchant-level tracking
                merchant_tracking = tags_db.get_merchant_tracking(trans.merchant)
                if merchant_tracking is not None:
                    is_tracked = merchant_tracking

        trans.is_tracked = is_tracked

    return transactions


def parse_file(file_path: str) -> List[Transaction]:
    """
    Auto-detect file format and parse accordingly
    Extracts billing month from folder structure (month=YYYY-MM)
    """
    import os
    import re
    filename = os.path.basename(file_path)

    # Extract billing month from folder path (e.g., month=2025-01)
    billing_month = None
    month_match = re.search(r'month=(\d{4}-\d{2})', file_path)
    if month_match:
        billing_month = month_match.group(1)

    # Detect format based on filename pattern
    if filename.startswith('transaction-details_export') or filename.startswith('max_'):
        return MaxParser.parse(file_path, billing_month)
    elif '_cal' in filename.lower() or filename.startswith('cal_scraped'):
        # Cal format: files with _cal in name or scraped cal files
        return CalParser.parse(file_path, billing_month)
    elif filename.startswith('isracart_scraped'):
        return IsracardParser.parse(file_path, billing_month)
    elif filename[0].isdigit() and filename.endswith('.xlsx'):
        # Isracard format: dddd_mm_yyyy.xlsx
        return IsracardParser.parse(file_path, billing_month)
    else:
        # Assume Cal format (Hebrew filename)
        return CalParser.parse(file_path, billing_month)
