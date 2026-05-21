#!/usr/bin/env python3
"""
BudgetApp - Budget tracking web application
"""
from flask import Flask, render_template, jsonify, request
import os
import glob
from parsers import parse_file, apply_tags_to_transactions, apply_tracking_to_transactions, Transaction
from tags_db import TagsDatabase
from bank_parser import get_bank_transactions, apply_bank_tags_to_transactions
from collections import defaultdict
from datetime import datetime
import pandas as pd
import refresh_engine

app = Flask(__name__)

# Configuration
CREDIT_FILES_DIR = 'credit_files'
tags_db = TagsDatabase()


# Custom Jinja2 filter for formatting numbers with commas
@app.template_filter('format_currency')
def format_currency(value):
    """Format number with thousands separator and 2 decimal places"""
    try:
        return f"{float(value):,.2f}"
    except (ValueError, TypeError):
        return value

# Email Configuration - Update these with your details
EMAIL_ENABLED = False  # Set to True to enable email sending
SMTP_SERVER = 'smtp.gmail.com'
SMTP_PORT = 587
SMTP_USER = os.environ.get('SMTP_USER', 'your-email@gmail.com')  # Your Gmail address
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', 'your-app-password')  # Gmail app password


def get_all_transactions():
    """Load all transactions from all credit card files"""
    transactions = []

    # Find all Excel files in credit_files directory
    pattern = os.path.join(CREDIT_FILES_DIR, '**', '*.xlsx')
    files = glob.glob(pattern, recursive=True)

    for file_path in files:
        # Skip system files
        if '.DS_Store' in file_path:
            continue

        try:
            trans_list = parse_file(file_path)
            transactions.extend(trans_list)
        except Exception as e:
            print(f"Error parsing {file_path}: {e}")

    # Apply saved tags to transactions
    transactions = apply_tags_to_transactions(transactions, tags_db)

    # Apply tracking status to transactions
    transactions = apply_tracking_to_transactions(transactions, tags_db)

    # Append manual (non-credit) expenses
    for row in tags_db.get_manual_expenses():
        t = Transaction(
            date=datetime.strptime(row['billing_month'] + '-01', '%Y-%m-%d'),
            merchant=row['merchant'],
            amount=row['amount'],
            currency='₪',
            card_provider='ידני',
            billing_month=row['billing_month'],
            is_manual=True,
            manual_id=row['id'],
        )
        date_key = row['billing_month'] + '-01'
        saved_tags = tags_db.get_transaction_tags(date_key, row['merchant'], row['amount'])
        if saved_tags:
            t.tags = saved_tags
        tracked = tags_db.get_transaction_tracking(date_key, row['merchant'], row['amount'])
        t.is_tracked = bool(tracked) if tracked is not None else False
        transactions.append(t)

    # Sort by date (newest first)
    transactions.sort(key=lambda x: x.date, reverse=True)

    return transactions


def calculate_metrics(transactions):
    """Calculate various spending metrics"""
    metrics = {
        'total_transactions': len(transactions),
        'total_spent': 0,
        'by_provider': defaultdict(float),
        'by_tag': defaultdict(float),
        'by_month': defaultdict(float),
        'top_merchants': defaultdict(float)
    }

    for trans in transactions:
        # Total spent (only positive amounts)
        if trans.amount > 0:
            metrics['total_spent'] += trans.amount

        # By provider
        metrics['by_provider'][trans.card_provider] += trans.amount

        # By tag (use only first tag to avoid duplicates)
        effective_tags = trans.get_effective_tags()
        if effective_tags:
            first_tag = effective_tags[0]
            metrics['by_tag'][first_tag] += trans.amount
        else:
            metrics['by_tag']['ללא תיוג'] += trans.amount

        # By month (using billing month)
        month_key = trans.billing_month if trans.billing_month else (trans.date.strftime('%Y-%m') if trans.date else None)
        if month_key:
            metrics['by_month'][month_key] += trans.amount

        # Top merchants
        metrics['top_merchants'][trans.merchant] += trans.amount

    # Convert to regular dicts and sort
    metrics['by_provider'] = dict(metrics['by_provider'])
    metrics['by_tag'] = dict(sorted(metrics['by_tag'].items(), key=lambda x: x[1], reverse=True))
    metrics['by_month'] = dict(sorted(metrics['by_month'].items()))
    metrics['top_merchants'] = dict(sorted(metrics['top_merchants'].items(), key=lambda x: x[1], reverse=True)[:10])

    return metrics


@app.route('/')
def index():
    """Main dashboard page"""
    # Get filter parameters
    month_filter = request.args.get('month', None)
    tag_filters = request.args.getlist('tags')  # Get multiple tags
    # Fallback to single tag for backwards compatibility
    if not tag_filters:
        single_tag = request.args.get('parent_tag', None)
        if single_tag:
            tag_filters = [single_tag]

    transactions = get_all_transactions()

    # Apply month filter if specified (using billing month)
    if month_filter:
        transactions = [t for t in transactions if t.billing_month == month_filter]

    # Apply tag filter if specified (OR logic - match ANY selected tag)
    if tag_filters:
        filtered_transactions = []
        for t in transactions:
            effective_tags = t.get_effective_tags()
            # Include if ANY of the transaction's tags match ANY of the selected filters
            if any(tag in effective_tags for tag in tag_filters):
                filtered_transactions.append(t)
        transactions = filtered_transactions

    metrics = calculate_metrics(transactions)

    # Get list of all available months (using billing month)
    all_months = set()
    for t in get_all_transactions():
        if t.billing_month:
            all_months.add(t.billing_month)
    available_months = sorted(list(all_months), reverse=True)

    # Get list of all available tags
    available_parent_tags = sorted(tags_db.get_tag_names())

    # Convert transactions to dicts for template
    trans_dicts = [t.to_dict() for t in transactions]

    return render_template('index.html',
                          transactions=trans_dicts,
                          metrics=metrics,
                          available_months=available_months,
                          selected_month=month_filter,
                          available_parent_tags=available_parent_tags,
                          selected_parent_tag=tag_filters[0] if tag_filters else None,
                          selected_tags=tag_filters)


@app.route('/api/transactions')
def api_transactions():
    """API endpoint for transactions data"""
    transactions = get_all_transactions()
    trans_dicts = [t.to_dict() for t in transactions]
    return jsonify(trans_dicts)


@app.route('/api/metrics')
def api_metrics():
    """API endpoint for metrics data"""
    transactions = get_all_transactions()
    metrics = calculate_metrics(transactions)
    return jsonify(metrics)


@app.route('/api/tags/merchant', methods=['POST'])
def save_merchant_tag():
    """Save persistent tags for a merchant"""
    data = request.json
    merchant_name = data.get('merchant')
    tags = data.get('tags')

    if not merchant_name or not tags:
        return jsonify({'error': 'merchant and tags are required'}), 400

    if not isinstance(tags, list):
        return jsonify({'error': 'tags must be an array'}), 400

    tags_db.set_merchant_tags(merchant_name, tags)
    return jsonify({'success': True, 'merchant': merchant_name, 'tags': tags})


@app.route('/api/tags/transaction', methods=['POST'])
def save_transaction_tag():
    """Save one-time tags for a specific transaction"""
    data = request.json
    date = data.get('date')
    merchant = data.get('merchant')
    amount = data.get('amount')
    tags = data.get('tags')

    if not all([date, merchant, amount is not None, tags]):
        return jsonify({'error': 'date, merchant, amount, and tags are required'}), 400

    if not isinstance(tags, list):
        return jsonify({'error': 'tags must be an array'}), 400

    tags_db.set_transaction_tags(date, merchant, float(amount), tags)
    return jsonify({'success': True})


@app.route('/api/tags/merchant/<merchant_name>', methods=['DELETE'])
def delete_merchant_tag(merchant_name):
    """Delete all merchant tags"""
    tags_db.delete_merchant_tags(merchant_name)
    return jsonify({'success': True})


@app.route('/api/tags/transaction', methods=['DELETE'])
def delete_transaction_tag():
    """Delete all tags for a specific transaction"""
    data = request.json
    date = data.get('date')
    merchant = data.get('merchant')
    amount = data.get('amount')

    if not all([date, merchant, amount is not None]):
        return jsonify({'error': 'date, merchant, and amount are required'}), 400

    tags_db.delete_transaction_tags(date, merchant, float(amount))
    return jsonify({'success': True})


@app.route('/api/tags/all')
def get_all_tags():
    """Get all unique tags used"""
    tags = tags_db.get_tag_names()
    merchant_tags = tags_db.get_all_merchant_tags()
    return jsonify({
        'tags': tags,
        'merchant_tags': merchant_tags
    })


@app.route('/api/tags/rename', methods=['POST'])
def rename_tag():
    """Rename a tag across all tables"""
    data = request.json
    old_name = data.get('old_name')
    new_name = data.get('new_name')

    if not old_name or not new_name:
        return jsonify({'error': 'old_name and new_name are required'}), 400

    if old_name == new_name:
        return jsonify({'error': 'Old and new names are identical'}), 400

    try:
        result = tags_db.rename_tag(old_name, new_name)
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': 'Internal error renaming tag'}), 500


@app.route('/api/tags/delete', methods=['POST'])
def delete_tag():
    """Delete a tag with optional reassignment"""
    data = request.json
    tag_name = data.get('tag')
    reassign_to = data.get('reassign_to', None)

    if not tag_name:
        return jsonify({'error': 'tag is required'}), 400

    try:
        result = tags_db.delete_tag(tag_name, reassign_to)
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': 'Internal error deleting tag'}), 500


@app.route('/api/tags/stats')
def get_tag_stats():
    """Get comprehensive statistics for all tags"""
    try:
        stats = tags_db.get_tag_statistics()
        return jsonify(stats)
    except Exception as e:
        return jsonify({'error': 'Internal error fetching statistics'}), 500


@app.route('/api/bank/transactions')
def api_bank_transactions():
    """API endpoint for bank transactions with tags and type overrides"""
    try:
        transactions = get_bank_transactions()
        transactions = apply_bank_tags_to_transactions(transactions, tags_db)
        trans_dicts = [t.to_dict() for t in transactions]
        return jsonify(trans_dicts)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/bank/income-expenses')
def api_bank_income_expenses():
    """API endpoint for income vs expenses aggregated by time period"""
    try:
        granularity = request.args.get('granularity', 'month')
        transactions = get_bank_transactions()
        transactions = apply_bank_tags_to_transactions(transactions, tags_db)

        data = defaultdict(lambda: {'income': 0, 'expenses': 0, 'net': 0, 'balance': 0})

        sorted_trans = sorted(transactions, key=lambda x: x.date if x.date else datetime.min)

        for trans in sorted_trans:
            if not trans.date:
                continue

            if granularity == 'week':
                period_key = trans.date.strftime('%Y-W%U')
                period_display = trans.date.strftime('%Y-W%U')
            else:
                period_key = trans.date.strftime('%Y-%m')
                period_display = period_key

            if trans.effective_type == 'income':
                data[period_key]['income'] += trans.amount
            else:
                data[period_key]['expenses'] += trans.amount

            data[period_key]['net'] = data[period_key]['income'] - data[period_key]['expenses']
            data[period_key]['period'] = period_display
            data[period_key]['balance'] = trans.balance

        result = [
            {
                'period': period,
                'income': values['income'],
                'expenses': values['expenses'],
                'net': values['net'],
                'balance': values['balance']
            }
            for period, values in sorted(data.items())
        ]

        total_income = sum(t.amount for t in transactions if t.effective_type == 'income')
        total_expenses = sum(t.amount for t in transactions if t.effective_type == 'expense')

        return jsonify({
            'data': result,
            'totals': {
                'income': total_income,
                'expenses': total_expenses,
                'net': total_income - total_expenses
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/bank/tags', methods=['POST'])
def save_bank_transaction_tag():
    """Save tags for a bank transaction"""
    data = request.json
    date = data.get('date')
    description = data.get('description')
    amount = data.get('amount')
    tags = data.get('tags')

    if not all([date, description, amount is not None, tags]):
        return jsonify({'error': 'date, description, amount, and tags are required'}), 400

    tags_db.set_bank_transaction_tags(date, description, float(amount), tags)
    return jsonify({'success': True})


@app.route('/api/bank/tags', methods=['DELETE'])
def delete_bank_transaction_tag():
    """Delete all tags for a bank transaction"""
    data = request.json
    date = data.get('date')
    description = data.get('description')
    amount = data.get('amount')

    if not all([date, description, amount is not None]):
        return jsonify({'error': 'date, description, and amount are required'}), 400

    tags_db.delete_bank_transaction_tags(date, description, float(amount))
    return jsonify({'success': True})


@app.route('/api/bank/type-override', methods=['POST'])
def save_bank_type_override():
    """Override income/expense type for a bank transaction"""
    data = request.json
    date = data.get('date')
    description = data.get('description')
    amount = data.get('amount')
    type_override = data.get('type')

    if not all([date, description, amount is not None, type_override]):
        return jsonify({'error': 'date, description, amount, and type are required'}), 400
    if type_override not in ('income', 'expense'):
        return jsonify({'error': 'type must be income or expense'}), 400

    tags_db.set_bank_type_override(date, description, float(amount), type_override)
    return jsonify({'success': True})


@app.route('/api/bank/type-override', methods=['DELETE'])
def delete_bank_type_override():
    """Remove type override for a bank transaction"""
    data = request.json
    date = data.get('date')
    description = data.get('description')
    amount = data.get('amount')

    if not all([date, description, amount is not None]):
        return jsonify({'error': 'date, description, and amount are required'}), 400

    tags_db.delete_bank_type_override(date, description, float(amount))
    return jsonify({'success': True})


@app.route('/api/tracking/merchant', methods=['POST'])
def save_merchant_tracking():
    """Save tracking status for a merchant"""
    data = request.json
    merchant_name = data.get('merchant')
    is_tracked = data.get('is_tracked')

    if not merchant_name or is_tracked is None:
        return jsonify({'error': 'merchant and is_tracked are required'}), 400

    tags_db.set_merchant_tracking(merchant_name, is_tracked)
    return jsonify({'success': True, 'merchant': merchant_name, 'is_tracked': is_tracked})


@app.route('/api/tracking/transaction', methods=['POST'])
def save_transaction_tracking():
    """Save tracking status for a specific transaction"""
    data = request.json
    date = data.get('date')
    merchant = data.get('merchant')
    amount = data.get('amount')
    is_tracked = data.get('is_tracked')

    if not all([date, merchant, amount is not None, is_tracked is not None]):
        return jsonify({'error': 'date, merchant, amount, and is_tracked are required'}), 400

    tags_db.set_transaction_tracking(date, merchant, float(amount), is_tracked)
    return jsonify({'success': True})


@app.route('/api/tracking/merchant/<merchant_name>', methods=['DELETE'])
def delete_merchant_tracking(merchant_name):
    """Delete merchant tracking status"""
    tags_db.delete_merchant_tracking(merchant_name)
    return jsonify({'success': True})


@app.route('/api/tracking/stats')
def get_tracking_stats():
    """Get statistics for tracked transactions"""
    try:
        transactions = get_all_transactions()

        # Filter tracked transactions
        tracked_transactions = [t for t in transactions if getattr(t, 'is_tracked', False)]

        # Group by month
        monthly_data = defaultdict(lambda: {'total': 0, 'count': 0})

        # Group by category (using first tag only to avoid duplicates)
        category_data = defaultdict(float)

        for trans in tracked_transactions:
            if trans.billing_month:
                month_key = trans.billing_month
                monthly_data[month_key]['total'] += trans.amount
                monthly_data[month_key]['count'] += 1

            # Use first tag/category only to avoid duplicate counting
            effective_tags = trans.get_effective_tags()
            if effective_tags:
                first_category = effective_tags[0]
            else:
                first_category = 'ללא תיוג'

            category_data[first_category] += trans.amount

        # Convert to list
        monthly_result = [
            {
                'month': month,
                'total': values['total'],
                'count': values['count']
            }
            for month, values in sorted(monthly_data.items())
        ]

        # Convert category data to list and sort by amount
        category_result = [
            {'category': cat, 'amount': amount}
            for cat, amount in sorted(category_data.items(), key=lambda x: x[1], reverse=True)
        ]

        # Calculate overall stats
        total_tracked = sum(t.amount for t in tracked_transactions)
        avg_per_month = sum(d['total'] for d in monthly_result) / len(monthly_result) if monthly_result else 0

        return jsonify({
            'monthly': monthly_result,
            'by_category': category_result,
            'totals': {
                'total': total_tracked,
                'count': len(tracked_transactions),
                'avg_per_month': avg_per_month,
                'months_count': len(monthly_result)
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/untracking/stats')
def get_untracking_stats():
    """Get statistics for untracked transactions"""
    try:
        transactions = get_all_transactions()

        # Filter untracked transactions
        untracked_transactions = [t for t in transactions if not getattr(t, 'is_tracked', False)]

        # Group by month
        monthly_data = defaultdict(lambda: {'total': 0, 'count': 0})

        # Group by category (using first tag only to avoid duplicates)
        category_data = defaultdict(float)

        for trans in untracked_transactions:
            if trans.billing_month:
                month_key = trans.billing_month
                monthly_data[month_key]['total'] += trans.amount
                monthly_data[month_key]['count'] += 1

            # Use first tag/category only to avoid duplicate counting
            effective_tags = trans.get_effective_tags()
            if effective_tags:
                first_category = effective_tags[0]
            else:
                first_category = 'ללא תיוג'

            category_data[first_category] += trans.amount

        # Convert to list
        monthly_result = [
            {
                'month': month,
                'total': values['total'],
                'count': values['count']
            }
            for month, values in sorted(monthly_data.items())
        ]

        # Convert category data to list and sort by amount
        category_result = [
            {'category': cat, 'amount': amount}
            for cat, amount in sorted(category_data.items(), key=lambda x: x[1], reverse=True)
        ]

        # Calculate overall stats
        total_untracked = sum(t.amount for t in untracked_transactions)
        avg_per_month = sum(d['total'] for d in monthly_result) / len(monthly_result) if monthly_result else 0

        return jsonify({
            'monthly': monthly_result,
            'by_category': category_result,
            'totals': {
                'total': total_untracked,
                'count': len(untracked_transactions),
                'avg_per_month': avg_per_month,
                'months_count': len(monthly_result)
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/bank/expenses-by-category')
def api_bank_expenses_by_category():
    """API endpoint for expenses by category (total and per month), respecting tags and type overrides"""
    try:
        transactions = get_bank_transactions()
        transactions = apply_bank_tags_to_transactions(transactions, tags_db)

        expense_totals = defaultdict(float)
        income_totals = defaultdict(float)
        expense_monthly = defaultdict(lambda: defaultdict(float))
        income_monthly = defaultdict(lambda: defaultdict(float))

        for trans in transactions:
            if not trans.date:
                continue

            # Use effective tags (manual tags > auto category)
            eff_tags = trans.get_effective_tags()
            amount = trans.amount
            month_key = trans.date.strftime('%Y-%m')

            for tag in eff_tags:
                if trans.effective_type == 'expense':
                    expense_totals[tag] += amount
                    expense_monthly[tag][month_key] += amount
                else:
                    income_totals[tag] += amount
                    income_monthly[tag][month_key] += amount

        sorted_expense_categories = sorted(expense_totals.items(), key=lambda x: x[1], reverse=True)
        sorted_income_categories = sorted(income_totals.items(), key=lambda x: x[1], reverse=True)

        result = {
            'expenses': {
                'totals': [
                    {'category': cat, 'amount': amount}
                    for cat, amount in sorted_expense_categories
                ],
                'monthly': {
                    cat: [
                        {'month': month, 'amount': amount}
                        for month, amount in sorted(expense_monthly[cat].items())
                    ]
                    for cat, _ in sorted_expense_categories
                }
            },
            'income': {
                'totals': [
                    {'category': cat, 'amount': amount}
                    for cat, amount in sorted_income_categories
                ],
                'monthly': {
                    cat: [
                        {'month': month, 'amount': amount}
                        for month, amount in sorted(income_monthly[cat].items())
                    ]
                    for cat, _ in sorted_income_categories
                }
            }
        }

        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/reports/generate', methods=['POST'])
def generate_report():
    """Generate and send email report for tracked transactions"""
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    import urllib.parse
    import json as json_lib

    try:
        data = request.json
        recipient_email = data.get('email')
        period = data.get('period', 'all')
        selected_months = data.get('selected_months', [])
        include_transactions = data.get('include_transactions', True)

        if not recipient_email:
            return jsonify({'error': 'Email is required'}), 400

        # Get all transactions
        transactions = get_all_transactions()

        # Filter for tracked transactions
        all_tracked = [t for t in transactions if getattr(t, 'is_tracked', False)]

        # Keep a copy for monthly chart (unfiltered)
        tracked_for_monthly_chart = all_tracked

        # Apply period filter for category data and transaction list
        tracked = all_tracked
        if period == 'current' and selected_months:
            tracked = [t for t in tracked if t.billing_month in selected_months]
        elif period != 'all':
            months_back = int(period)
            all_months = sorted(set(t.billing_month for t in tracked if t.billing_month), reverse=True)
            recent_months = all_months[:months_back]
            tracked = [t for t in tracked if t.billing_month in recent_months]

        # Calculate monthly data from ALL tracked transactions (for chart)
        monthly_data_all = defaultdict(float)
        for t in tracked_for_monthly_chart:
            if t.billing_month:
                monthly_data_all[t.billing_month] += t.amount

        # For the email chart: Show last 4 months relative to the selected period
        # If filtering by specific months, use the latest selected month as reference
        reference_month = None
        if period == 'current' and selected_months:
            # Get the latest month from selected_months
            reference_month = max(selected_months)
            # Get all months up to and including the reference month
            all_months_sorted = sorted([
                (month, amount) for month, amount in monthly_data_all.items()
                if month <= reference_month
            ], reverse=True)
        else:
            # Otherwise use the most recent available month
            all_months_sorted = sorted(monthly_data_all.items(), reverse=True)
            # Set reference month to the most recent month
            if all_months_sorted:
                reference_month = all_months_sorted[0][0]

        last_4_months = all_months_sorted[:4]

        # Calculate stats from filtered tracked transactions
        monthly_data = defaultdict(float)
        category_data = defaultdict(float)

        for t in tracked:
            if t.billing_month:
                monthly_data[t.billing_month] += t.amount

            # Use first tag for category
            tags = t.get_effective_tags()
            category = tags[0] if tags else 'ללא תיוג'
            category_data[category] += t.amount

        # Sort data
        monthly_sorted = sorted(monthly_data.items())
        category_sorted = sorted(category_data.items(), key=lambda x: x[1], reverse=True)
        last_4_months_sorted = sorted(last_4_months)  # Sort chronologically for chart

        # Calculate averages
        if len(last_4_months) >= 4:
            # Average of months 2-4 (excluding most recent)
            avg_months_2_to_4 = sum(m[1] for m in last_4_months[1:4]) / 3
            # Average of all 4 months
            avg_all_4 = sum(m[1] for m in last_4_months) / 4
        elif len(last_4_months) >= 3:
            # If we have 3 months, average of months 2-3
            avg_months_2_to_4 = sum(m[1] for m in last_4_months[1:3]) / 2
            avg_all_4 = sum(m[1] for m in last_4_months) / len(last_4_months)
        else:
            # Not enough data
            avg_months_2_to_4 = sum(m[1] for m in last_4_months[1:]) / len(last_4_months[1:]) if len(last_4_months) > 1 else 0
            avg_all_4 = sum(m[1] for m in last_4_months) / len(last_4_months) if last_4_months else 0

        # Generate chart URLs using QuickChart.io
        # Monthly bar chart - format data with labels (last 4 months only)
        monthly_labels = []
        monthly_values = []
        for month, value in last_4_months_sorted:
            monthly_labels.append(month)
            monthly_values.append(round(value, 0))  # Round to whole numbers

        monthly_chart_config = {
            'type': 'bar',
            'data': {
                'labels': monthly_labels,
                'datasets': [{
                    'label': 'הוצאות במעקב (₪)',
                    'data': monthly_values,
                    'backgroundColor': 'rgba(37, 99, 235, 0.8)'
                }]
            },
            'options': {
                'scales': {
                    'yAxes': [{
                        'ticks': {
                            'beginAtZero': True
                        }
                    }]
                },
                'plugins': {
                    'datalabels': {
                        'display': True,
                        'anchor': 'end',
                        'align': 'top',
                        'font': {'weight': 'bold', 'size': 12}
                    }
                }
            }
        }

        # Category pie chart with better formatting and colors
        pie_labels = []
        pie_values = []
        for cat, value in category_sorted[:10]:
            pie_labels.append(cat)
            pie_values.append(round(value, 0))  # Round to whole numbers

        pie_chart_config = {
            'type': 'outlabeledPie',  # Better for showing values outside
            'data': {
                'labels': pie_labels,
                'datasets': [{
                    'data': pie_values,
                    'backgroundColor': [
                        '#2563eb', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6',
                        '#ec4899', '#0ea5e9', '#22c55e', '#fb923c', '#a855f7'
                    ]
                }]
            },
            'options': {
                'plugins': {
                    'legend': {
                        'display': True,
                        'position': 'right'
                    },
                    'outlabels': {
                        'text': '%l: ₪%v',
                        'color': 'black',
                        'stretch': 15,
                        'font': {
                            'resizable': True,
                            'minSize': 10,
                            'maxSize': 14
                        }
                    }
                }
            }
        }

        monthly_chart_url = f"https://quickchart.io/chart?c={urllib.parse.quote(json_lib.dumps(monthly_chart_config))}&width=600&height=300"
        pie_chart_url = f"https://quickchart.io/chart?c={urllib.parse.quote(json_lib.dumps(pie_chart_config))}&width=400&height=400"

        # Build HTML email
        total = sum(t.amount for t in tracked)

        html = f"""
        <html dir="rtl">
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; background: #f5f5f5; padding: 20px; }}
                .container {{ max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; }}
                h1 {{ color: #2563eb; }}
                .stats {{ display: flex; gap: 15px; margin: 20px 0; flex-wrap: wrap; }}
                .stat-card {{ flex: 1; min-width: 140px; background: #f9fafb; padding: 15px; border-radius: 8px; text-align: center; }}
                .stat-value {{ font-size: 22px; font-weight: bold; color: #2563eb; }}
                .stat-label {{ color: #666; margin-top: 5px; font-size: 13px; }}
                img {{ max-width: 100%; height: auto; }}
                table {{ width: 100%; border-collapse: collapse; margin-top: 20px; }}
                th, td {{ padding: 10px; text-align: right; border-bottom: 1px solid #eee; }}
                th {{ background: #f9fafb; font-weight: bold; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>📊 BudgetApp - דוח מעקב הוצאות</h1>
                <p>דוח עבור: {len(monthly_sorted)} חודשים | {len(tracked)} עסקאות | חודש אחרון: {reference_month if reference_month else 'לא זמין'}</p>

                <div class="stats">
                    <div class="stat-card">
                        <div class="stat-value">₪{total:,.0f}</div>
                        <div class="stat-label">סה"כ הוצאות</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-value">₪{avg_all_4:,.0f}</div>
                        <div class="stat-label">ממוצע 4 חודשים</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-value">₪{avg_months_2_to_4:,.0f}</div>
                        <div class="stat-label">ממוצע שלושה חודשים מלאים אחרונים</div>
                    </div>
                    <div class="stat-card">
                        <div class="stat-value">{len(tracked)}</div>
                        <div class="stat-label">עסקאות</div>
                    </div>
                </div>

                <h2>הוצאות ב-4 חודשים אחרונים</h2>
                <img src="{monthly_chart_url}" alt="Monthly Chart">

                <h2>פילוח לפי קטגוריה</h2>
                <img src="{pie_chart_url}" alt="Category Pie Chart">
        """

        # Add transactions table if requested
        if include_transactions:
            html += """
                <h2>רשימת עסקאות</h2>
                <table>
                    <tr>
                        <th>תאריך</th>
                        <th>בית עסק</th>
                        <th>סכום</th>
                        <th>קטגוריה</th>
                    </tr>
            """
            # Sort by category first, then by date (newest first within each category)
            def sort_key(t):
                tags = t.get_effective_tags()
                category = tags[0] if tags else 'ללא תיוג'
                # Return tuple: (category, negative date for reverse date order within category)
                return (category, -(t.date.timestamp() if t.date else 0))

            for t in sorted(tracked, key=sort_key)[:100]:
                tags = t.get_effective_tags()
                category = tags[0] if tags else 'ללא תיוג'
                html += f"""
                    <tr>
                        <td>{t.date.strftime('%Y-%m-%d') if t.date else ''}</td>
                        <td>{t.merchant}</td>
                        <td>₪{t.amount:,.2f}</td>
                        <td>{category}</td>
                    </tr>
                """
            html += "</table>"

        html += """
            <p style="margin-top: 30px; color: #666; font-size: 12px;">
                דוח זה נוצר אוטומטית על ידי BudgetApp
            </p>
            </div>
        </body>
        </html>
        """

        # Prepare email message
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'BudgetApp - דוח הוצאות - {datetime.now().strftime("%Y-%m-%d")}'
        msg['From'] = SMTP_USER if EMAIL_ENABLED else 'BudgetApp <noreply@budgetapp.com>'
        msg['To'] = recipient_email

        html_part = MIMEText(html, 'html', 'utf-8')
        msg.attach(html_part)

        # Send email if enabled
        if EMAIL_ENABLED:
            try:
                print(f"Sending report to {recipient_email}...")
                server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
                server.starttls()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
                server.quit()
                print(f"✅ Email sent successfully to {recipient_email}")

                return jsonify({
                    'success': True,
                    'message': f'דוח נשלח בהצלחה ל-{recipient_email}',
                    'transactions_count': len(tracked)
                })
            except Exception as email_error:
                print(f"❌ Email sending failed: {email_error}")
                return jsonify({
                    'error': f'שגיאה בשליחת מייל: {str(email_error)}',
                    'hint': 'ודא שהגדרת App Password נכון ב-Gmail'
                }), 500
        else:
            # Email disabled - return success but note that it wasn't sent
            print(f"Report generated for {recipient_email} (sending disabled)")
            print(f"Would send email with {len(tracked)} transactions")

            return jsonify({
                'success': False,
                'message': 'הדוח נוצר אך המייל לא נשלח',
                'note': 'BudgetApp: יש להפעיל שליחת מיילים ב-app.py (EMAIL_ENABLED = True)',
                'transactions_count': len(tracked)
            })

    except Exception as e:
        print(f"Error generating report: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/manual-expenses', methods=['POST'])
def add_manual_expense():
    data = request.json
    billing_month = data.get('billing_month', '').strip()
    amount = data.get('amount')
    merchant = data.get('merchant', '').strip()
    tag = data.get('tag', '').strip()

    if not billing_month or amount is None or not merchant:
        return jsonify({'error': 'נדרשים: חודש, סכום ושם בית עסק'}), 400

    try:
        amount = float(amount)
        if amount <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return jsonify({'error': 'סכום לא תקין'}), 400

    is_tracked = bool(data.get('is_tracked', False))
    expense_id = tags_db.add_manual_expense(billing_month, amount, merchant)
    if tag:
        tags_db.set_transaction_tags(billing_month + '-01', merchant, amount, [tag])
    if is_tracked:
        tags_db.set_transaction_tracking(billing_month + '-01', merchant, amount, True)
    return jsonify({'success': True, 'id': expense_id})


@app.route('/api/manual-expenses/<int:expense_id>', methods=['DELETE'])
def delete_manual_expense(expense_id):
    if not tags_db.delete_manual_expense(expense_id):
        return jsonify({'error': 'לא נמצא'}), 404
    return jsonify({'success': True})


@app.route('/api/scraper/setup-status')
def scraper_setup_status():
    """Return Node.js + credentials setup state for the refresh UI."""
    import shutil as _shutil
    node_installed = _shutil.which('node') is not None

    creds_path = os.path.join(os.path.dirname(__file__), 'credentials.json')
    credentials_exist = os.path.exists(creds_path)
    providers_configured = []

    if credentials_exist:
        try:
            import json as _json
            with open(creds_path) as f:
                creds = _json.load(f)
            # isracard uses 'id'; cal and max use 'username'
            key_map = {'isracard': 'id', 'cal': 'username', 'max': 'username', 'hapoalim': 'userCode'}
            for provider in ['isracard', 'cal', 'max', 'hapoalim']:
                p_creds = creds.get(provider, {})
                key = key_map[provider]
                val = p_creds.get(key, '')
                if val and not str(val).startswith('YOUR_'):
                    providers_configured.append(provider)
        except Exception:
            pass

    return jsonify({
        'node_installed': node_installed,
        'credentials_exist': credentials_exist,
        'providers_configured': providers_configured,
    })


@app.route('/api/scraper/start', methods=['POST'])
def scraper_start():
    """Start a scrape job. Body: {month, providers:[...], start_date?, end_date?}. Returns {job_id}."""
    data = request.json
    month = data.get('month')
    providers = data.get('providers', [])
    start_date = data.get('start_date') or None   # YYYY-MM-DD, optional
    end_date = data.get('end_date') or None       # YYYY-MM-DD, optional

    if not month or not providers:
        return jsonify({'error': 'month and providers are required'}), 400

    job_id = refresh_engine.start_job(month, providers, start_date=start_date, end_date=end_date)
    return jsonify({'job_id': job_id})


@app.route('/api/scraper/status/<job_id>')
def scraper_status(job_id):
    """Return current job status. Returns {status, providers:{...}}."""
    status = refresh_engine.get_job_status(job_id)
    if status is None:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify(status)


@app.route('/api/scraper/otp', methods=['POST'])
def scraper_otp():
    """Submit OTP for a waiting provider. Body: {job_id, provider, otp}."""
    data = request.json
    job_id = data.get('job_id')
    provider = data.get('provider')
    otp = data.get('otp')

    if not all([job_id, provider, otp]):
        return jsonify({'error': 'job_id, provider, and otp are required'}), 400

    success = refresh_engine.submit_otp(job_id, provider, otp)
    if not success:
        return jsonify({'error': 'Job or provider not found'}), 404
    return jsonify({'success': True})


@app.route('/api/scraper/job/<job_id>', methods=['DELETE'])
def scraper_cancel(job_id):
    """Cancel a running scrape job."""
    success = refresh_engine.cancel_job(job_id)
    if not success:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify({'success': True})


if __name__ == '__main__':
    app.run(debug=True, port=5001)
