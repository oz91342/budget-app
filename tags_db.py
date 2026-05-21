#!/usr/bin/env python3
"""
Multi-tag management system with SQLite backend
"""
import sqlite3
import os
from typing import Optional, Dict, List
from datetime import datetime


class TagsDatabase:
    """Manages multi-tag assignments for merchants and transactions"""

    def __init__(self, db_path='data/tags.db'):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        """Initialize database tables for multi-tag system"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        # Enable WAL mode for better concurrency
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA busy_timeout=30000')

        # Master tags table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Many-to-many: merchants to tags
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchant_tag_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                merchant_name TEXT NOT NULL,
                tag_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE,
                UNIQUE(merchant_name, tag_id)
            )
        ''')

        # Many-to-many: transactions to tags
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS transaction_tag_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_date TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                amount REAL NOT NULL,
                tag_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE,
                UNIQUE(transaction_date, merchant_name, amount, tag_id)
            )
        ''')

        # Create indices for better performance
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_merchant_tag_assignments_merchant
            ON merchant_tag_assignments(merchant_name)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_merchant_tag_assignments_tag
            ON merchant_tag_assignments(tag_id)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_transaction_tag_assignments_transaction
            ON transaction_tag_assignments(transaction_date, merchant_name, amount)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_transaction_tag_assignments_tag
            ON transaction_tag_assignments(tag_id)
        ''')

        # Tracking tables - for marking transactions as "tracked" (מעקב פעיל)
        # Merchant-level tracking (all transactions from this merchant are tracked)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchant_tracking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                merchant_name TEXT UNIQUE NOT NULL,
                is_tracked BOOLEAN NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Transaction-level tracking (specific transaction override)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS transaction_tracking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_date TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                amount REAL NOT NULL,
                is_tracked BOOLEAN NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(transaction_date, merchant_name, amount)
            )
        ''')

        # Create indices for tracking tables
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_merchant_tracking_merchant
            ON merchant_tracking(merchant_name)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_transaction_tracking_transaction
            ON transaction_tracking(transaction_date, merchant_name, amount)
        ''')

        # ---- Bank transaction tags ----
        # Tags for bank transactions (identified by date + description + amount)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS bank_transaction_tag_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_date TEXT NOT NULL,
                description TEXT NOT NULL,
                amount REAL NOT NULL,
                tag_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE,
                UNIQUE(transaction_date, description, amount, tag_id)
            )
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_bank_tag_assignments_txn
            ON bank_transaction_tag_assignments(transaction_date, description, amount)
        ''')

        # Override income/expense type for a bank transaction
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS bank_transaction_type_overrides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_date TEXT NOT NULL,
                description TEXT NOT NULL,
                amount REAL NOT NULL,
                type_override TEXT NOT NULL CHECK(type_override IN ('income', 'expense')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(transaction_date, description, amount)
            )
        ''')

        # Manual expenses (non-credit expenses entered by the user)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS manual_expenses (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                billing_month TEXT NOT NULL,
                amount      REAL NOT NULL,
                merchant    TEXT NOT NULL,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        conn.commit()
        conn.close()

    # ============= Manual Expenses =============

    def add_manual_expense(self, billing_month: str, amount: float, merchant: str) -> int:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute(
            'INSERT INTO manual_expenses (billing_month, amount, merchant) VALUES (?, ?, ?)',
            (billing_month, amount, merchant)
        )
        expense_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return expense_id

    def get_manual_expenses(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, billing_month, amount, merchant FROM manual_expenses ORDER BY billing_month DESC, created_at DESC'
        )
        rows = cursor.fetchall()
        conn.close()
        return [{'id': r[0], 'billing_month': r[1], 'amount': r[2], 'merchant': r[3]} for r in rows]

    def delete_manual_expense(self, expense_id: int) -> bool:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        # Also clean up any transaction-level tags saved for this expense
        cursor.execute(
            'SELECT billing_month, amount, merchant FROM manual_expenses WHERE id = ?',
            (expense_id,)
        )
        row = cursor.fetchone()
        if row:
            date_key = row[0] + '-01'
            cursor.execute(
                'DELETE FROM transaction_tag_assignments WHERE transaction_date = ? AND merchant_name = ? AND amount = ?',
                (date_key, row[2], row[1])
            )
        cursor.execute('DELETE FROM manual_expenses WHERE id = ?', (expense_id,))
        deleted = cursor.rowcount > 0
        conn.commit()
        conn.close()
        return deleted

    # ============= Tag Management =============

    def get_all_tags(self) -> List[Dict]:
        """Get all tags with their IDs"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('SELECT id, name FROM tags ORDER BY name')
        results = cursor.fetchall()
        conn.close()

        return [{'id': row[0], 'name': row[1]} for row in results]

    def get_tag_names(self) -> List[str]:
        """Get list of all tag names (for backwards compatibility)"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('SELECT name FROM tags ORDER BY name')
        results = cursor.fetchall()
        conn.close()

        return [row[0] for row in results]

    def create_tag(self, name: str) -> int:
        """
        Create a new tag
        Returns the tag ID
        Raises ValueError if tag already exists
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            cursor.execute('INSERT INTO tags (name) VALUES (?)', (name,))
            tag_id = cursor.lastrowid
            conn.commit()
            return tag_id
        except sqlite3.IntegrityError:
            raise ValueError(f"Tag '{name}' already exists")
        finally:
            conn.close()

    def get_tag_id(self, name: str) -> Optional[int]:
        """Get tag ID by name"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('SELECT id FROM tags WHERE name = ?', (name,))
        result = cursor.fetchone()
        conn.close()

        return result[0] if result else None

    def get_or_create_tag(self, name: str) -> int:
        """Get existing tag ID or create new tag"""
        tag_id = self.get_tag_id(name)
        if tag_id:
            return tag_id
        return self.create_tag(name)

    def rename_tag(self, old_name: str, new_name: str) -> Dict[str, any]:
        """
        Rename a tag (updates all assignments automatically via foreign keys)

        Args:
            old_name: Current tag name
            new_name: New tag name

        Returns:
            Dict with 'success' and affected counts

        Raises:
            ValueError: If validation fails
        """
        if old_name == new_name:
            raise ValueError("Old and new names are identical")

        # Check if new name already exists
        if self.get_tag_id(new_name) and old_name != new_name:
            raise ValueError(f"Tag '{new_name}' already exists")

        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            conn.execute('BEGIN TRANSACTION')

            # Get tag ID
            cursor.execute('SELECT id FROM tags WHERE name = ?', (old_name,))
            result = cursor.fetchone()
            if not result:
                raise ValueError(f"Tag '{old_name}' not found")

            tag_id = result[0]

            # Count affected records
            cursor.execute('''
                SELECT COUNT(*) FROM merchant_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            merchant_count = cursor.fetchone()[0]

            cursor.execute('''
                SELECT COUNT(*) FROM transaction_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            transaction_count = cursor.fetchone()[0]

            # Update tag name
            cursor.execute('UPDATE tags SET name = ? WHERE id = ?', (new_name, tag_id))

            conn.commit()

            return {
                'success': True,
                'affected_counts': {
                    'merchants': merchant_count,
                    'transactions': transaction_count
                }
            }

        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    def delete_tag(self, tag_name: str, reassign_to: Optional[str] = None) -> Dict[str, any]:
        """
        Delete a tag with optional reassignment

        Args:
            tag_name: Tag to delete
            reassign_to: If provided, reassign all uses to this tag before deleting

        Returns:
            Dict with success status and affected counts
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            conn.execute('BEGIN TRANSACTION')

            # Get tag ID
            cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
            result = cursor.fetchone()
            if not result:
                raise ValueError(f"Tag '{tag_name}' not found")

            tag_id = result[0]

            # Count affected records
            cursor.execute('''
                SELECT COUNT(*) FROM merchant_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            merchant_count = cursor.fetchone()[0]

            cursor.execute('''
                SELECT COUNT(*) FROM transaction_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            transaction_count = cursor.fetchone()[0]

            # Handle reassignment if requested
            if reassign_to:
                if reassign_to == tag_name:
                    raise ValueError("Cannot reassign tag to itself")

                new_tag_id = self.get_or_create_tag(reassign_to)

                # Reassign merchant tags (ignore duplicates)
                cursor.execute('''
                    INSERT OR IGNORE INTO merchant_tag_assignments (merchant_name, tag_id)
                    SELECT merchant_name, ? FROM merchant_tag_assignments WHERE tag_id = ?
                ''', (new_tag_id, tag_id))

                # Reassign transaction tags (ignore duplicates)
                cursor.execute('''
                    INSERT OR IGNORE INTO transaction_tag_assignments
                    (transaction_date, merchant_name, amount, tag_id)
                    SELECT transaction_date, merchant_name, amount, ?
                    FROM transaction_tag_assignments WHERE tag_id = ?
                ''', (new_tag_id, tag_id))

            # Delete the tag (CASCADE will delete all assignments)
            cursor.execute('DELETE FROM tags WHERE id = ?', (tag_id,))

            conn.commit()

            return {
                'success': True,
                'affected_counts': {
                    'merchants': merchant_count,
                    'transactions': transaction_count
                }
            }

        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    # ============= Merchant Tags =============

    def get_merchant_tags(self, merchant_name: str) -> List[str]:
        """Get all tags for a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT t.name
            FROM merchant_tag_assignments mta
            JOIN tags t ON mta.tag_id = t.id
            WHERE mta.merchant_name = ?
            ORDER BY t.name
        ''', (merchant_name,))

        results = cursor.fetchall()
        conn.close()

        return [row[0] for row in results]

    def set_merchant_tags(self, merchant_name: str, tag_names: List[str]):
        """
        Replace all tags for a merchant
        Creates new tags if they don't exist
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            conn.execute('BEGIN TRANSACTION')

            # Delete existing tags for this merchant
            cursor.execute('''
                DELETE FROM merchant_tag_assignments WHERE merchant_name = ?
            ''', (merchant_name,))

            # Add new tags
            for tag_name in tag_names:
                # Get or create tag within same connection
                cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
                result = cursor.fetchone()

                if result:
                    tag_id = result[0]
                else:
                    # Create new tag
                    cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
                    tag_id = cursor.lastrowid

                # Add merchant tag assignment
                cursor.execute('''
                    INSERT OR IGNORE INTO merchant_tag_assignments (merchant_name, tag_id)
                    VALUES (?, ?)
                ''', (merchant_name, tag_id))

            conn.commit()

        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    def add_merchant_tag(self, merchant_name: str, tag_name: str):
        """Add a single tag to a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            # Get or create tag within same connection
            cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
            result = cursor.fetchone()

            if result:
                tag_id = result[0]
            else:
                cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
                tag_id = cursor.lastrowid

            cursor.execute('''
                INSERT OR IGNORE INTO merchant_tag_assignments (merchant_name, tag_id)
                VALUES (?, ?)
            ''', (merchant_name, tag_id))
            conn.commit()
        finally:
            conn.close()

    def remove_merchant_tag(self, merchant_name: str, tag_name: str):
        """Remove a single tag from a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            cursor.execute('''
                DELETE FROM merchant_tag_assignments
                WHERE merchant_name = ? AND tag_id = (SELECT id FROM tags WHERE name = ?)
            ''', (merchant_name, tag_name))
            conn.commit()
        finally:
            conn.close()

    def delete_merchant_tags(self, merchant_name: str):
        """Delete all tags for a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            DELETE FROM merchant_tag_assignments WHERE merchant_name = ?
        ''', (merchant_name,))

        conn.commit()
        conn.close()

    def delete_transaction_tags(self, date: str, merchant: str, amount: float):
        """Delete all tags for a specific transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            DELETE FROM transaction_tag_assignments
            WHERE transaction_date = ? AND merchant_name = ? AND amount = ?
        ''', (date, merchant, amount))

        conn.commit()
        conn.close()

    def get_all_merchant_tags(self) -> Dict[str, List[str]]:
        """Get all merchant tags as dict {merchant_name: [tag_names]}"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT mta.merchant_name, t.name
            FROM merchant_tag_assignments mta
            JOIN tags t ON mta.tag_id = t.id
            ORDER BY mta.merchant_name, t.name
        ''')

        results = cursor.fetchall()
        conn.close()

        # Group by merchant
        merchant_tags = {}
        for merchant, tag in results:
            if merchant not in merchant_tags:
                merchant_tags[merchant] = []
            merchant_tags[merchant].append(tag)

        return merchant_tags

    # ============= Transaction Tags =============

    def get_transaction_tags(self, transaction_date: str, merchant_name: str, amount: float) -> List[str]:
        """Get all tags for a specific transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT t.name
            FROM transaction_tag_assignments tta
            JOIN tags t ON tta.tag_id = t.id
            WHERE tta.transaction_date = ? AND tta.merchant_name = ? AND tta.amount = ?
            ORDER BY t.name
        ''', (transaction_date, merchant_name, amount))

        results = cursor.fetchall()
        conn.close()

        return [row[0] for row in results]

    def set_transaction_tags(self, transaction_date: str, merchant_name: str, amount: float, tag_names: List[str]):
        """
        Replace all tags for a transaction
        Creates new tags if they don't exist
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            conn.execute('BEGIN TRANSACTION')

            # Delete existing tags for this transaction
            cursor.execute('''
                DELETE FROM transaction_tag_assignments
                WHERE transaction_date = ? AND merchant_name = ? AND amount = ?
            ''', (transaction_date, merchant_name, amount))

            # Add new tags
            for tag_name in tag_names:
                # Get or create tag within same connection
                cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
                result = cursor.fetchone()

                if result:
                    tag_id = result[0]
                else:
                    cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
                    tag_id = cursor.lastrowid

                cursor.execute('''
                    INSERT OR IGNORE INTO transaction_tag_assignments
                    (transaction_date, merchant_name, amount, tag_id)
                    VALUES (?, ?, ?, ?)
                ''', (transaction_date, merchant_name, amount, tag_id))

            conn.commit()

        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    def add_transaction_tag(self, transaction_date: str, merchant_name: str, amount: float, tag_name: str):
        """Add a single tag to a transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            # Get or create tag within same connection
            cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
            result = cursor.fetchone()

            if result:
                tag_id = result[0]
            else:
                cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
                tag_id = cursor.lastrowid

            cursor.execute('''
                INSERT OR IGNORE INTO transaction_tag_assignments
                (transaction_date, merchant_name, amount, tag_id)
                VALUES (?, ?, ?, ?)
            ''', (transaction_date, merchant_name, amount, tag_id))
            conn.commit()
        finally:
            conn.close()

    def remove_transaction_tag(self, transaction_date: str, merchant_name: str, amount: float, tag_name: str):
        """Remove a single tag from a transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            cursor.execute('''
                DELETE FROM transaction_tag_assignments
                WHERE transaction_date = ? AND merchant_name = ? AND amount = ?
                AND tag_id = (SELECT id FROM tags WHERE name = ?)
            ''', (transaction_date, merchant_name, amount, tag_name))
            conn.commit()
        finally:
            conn.close()

    # ============= Statistics =============

    def get_tag_statistics(self) -> Dict[str, Dict]:
        """
        Get comprehensive statistics for all tags

        Returns:
            Dict mapping tag_name to statistics:
            {
                'tag_name': {
                    'merchant_count': int,
                    'transaction_count': int,
                    'total_uses': int
                }
            }
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        stats = {}
        all_tags = self.get_tag_names()

        for tag in all_tags:
            tag_id = self.get_tag_id(tag)

            # Count merchant uses
            cursor.execute('''
                SELECT COUNT(*) FROM merchant_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            merchant_count = cursor.fetchone()[0]

            # Count transaction uses
            cursor.execute('''
                SELECT COUNT(*) FROM transaction_tag_assignments WHERE tag_id = ?
            ''', (tag_id,))
            transaction_count = cursor.fetchone()[0]

            stats[tag] = {
                'merchant_count': merchant_count,
                'transaction_count': transaction_count,
                'total_uses': merchant_count + transaction_count
            }

        conn.close()
        return stats

    # ============= Bank Transaction Tags =============

    def get_bank_transaction_tags(self, transaction_date: str, description: str, amount: float) -> List[str]:
        """Get all tags for a specific bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT t.name
            FROM bank_transaction_tag_assignments bta
            JOIN tags t ON bta.tag_id = t.id
            WHERE bta.transaction_date = ? AND bta.description = ? AND bta.amount = ?
            ORDER BY t.name
        ''', (transaction_date, description, amount))

        results = cursor.fetchall()
        conn.close()
        return [row[0] for row in results]

    def set_bank_transaction_tags(self, transaction_date: str, description: str, amount: float, tag_names: List[str]):
        """Replace all tags for a bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        try:
            conn.execute('BEGIN TRANSACTION')

            cursor.execute('''
                DELETE FROM bank_transaction_tag_assignments
                WHERE transaction_date = ? AND description = ? AND amount = ?
            ''', (transaction_date, description, amount))

            for tag_name in tag_names:
                cursor.execute('SELECT id FROM tags WHERE name = ?', (tag_name,))
                result = cursor.fetchone()
                if result:
                    tag_id = result[0]
                else:
                    cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
                    tag_id = cursor.lastrowid

                cursor.execute('''
                    INSERT OR IGNORE INTO bank_transaction_tag_assignments
                    (transaction_date, description, amount, tag_id) VALUES (?, ?, ?, ?)
                ''', (transaction_date, description, amount, tag_id))

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def delete_bank_transaction_tags(self, transaction_date: str, description: str, amount: float):
        """Delete all tags for a specific bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute('''
            DELETE FROM bank_transaction_tag_assignments
            WHERE transaction_date = ? AND description = ? AND amount = ?
        ''', (transaction_date, description, amount))
        conn.commit()
        conn.close()

    # ============= Bank Transaction Type Override =============

    def get_bank_type_override(self, transaction_date: str, description: str, amount: float) -> Optional[str]:
        """Get income/expense type override for a bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT type_override FROM bank_transaction_type_overrides
            WHERE transaction_date = ? AND description = ? AND amount = ?
        ''', (transaction_date, description, amount))
        result = cursor.fetchone()
        conn.close()
        return result[0] if result else None

    def set_bank_type_override(self, transaction_date: str, description: str, amount: float, type_override: str):
        """Set income/expense type override for a bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO bank_transaction_type_overrides (transaction_date, description, amount, type_override)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(transaction_date, description, amount)
            DO UPDATE SET type_override = excluded.type_override, updated_at = CURRENT_TIMESTAMP
        ''', (transaction_date, description, amount, type_override))
        conn.commit()
        conn.close()

    def delete_bank_type_override(self, transaction_date: str, description: str, amount: float):
        """Remove type override for a bank transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute('''
            DELETE FROM bank_transaction_type_overrides
            WHERE transaction_date = ? AND description = ? AND amount = ?
        ''', (transaction_date, description, amount))
        conn.commit()
        conn.close()

    def get_all_bank_type_overrides(self) -> Dict:
        """Get all bank type overrides as dict {(date,desc,amount): type}"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()
        cursor.execute('SELECT transaction_date, description, amount, type_override FROM bank_transaction_type_overrides')
        results = cursor.fetchall()
        conn.close()
        return {(r[0], r[1], r[2]): r[3] for r in results}

    # ============= Tracking Management (מעקב פעיל) =============

    def set_merchant_tracking(self, merchant_name: str, is_tracked: bool):
        """Set tracking status for all transactions from a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            INSERT INTO merchant_tracking (merchant_name, is_tracked, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(merchant_name)
            DO UPDATE SET is_tracked = ?, updated_at = CURRENT_TIMESTAMP
        ''', (merchant_name, is_tracked, is_tracked))

        conn.commit()
        conn.close()

    def get_merchant_tracking(self, merchant_name: str) -> Optional[bool]:
        """Get tracking status for a merchant (None if not set)"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT is_tracked FROM merchant_tracking WHERE merchant_name = ?
        ''', (merchant_name,))
        result = cursor.fetchone()
        conn.close()

        return bool(result[0]) if result else None

    def delete_merchant_tracking(self, merchant_name: str):
        """Remove tracking status for a merchant"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('DELETE FROM merchant_tracking WHERE merchant_name = ?', (merchant_name,))
        conn.commit()
        conn.close()

    def set_transaction_tracking(self, date: str, merchant: str, amount: float, is_tracked: bool):
        """Set tracking status for a specific transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            INSERT INTO transaction_tracking (transaction_date, merchant_name, amount, is_tracked, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(transaction_date, merchant_name, amount)
            DO UPDATE SET is_tracked = ?, updated_at = CURRENT_TIMESTAMP
        ''', (date, merchant, amount, is_tracked, is_tracked))

        conn.commit()
        conn.close()

    def get_transaction_tracking(self, date: str, merchant: str, amount: float) -> Optional[bool]:
        """Get tracking status for a specific transaction (None if not set)"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT is_tracked FROM transaction_tracking
            WHERE transaction_date = ? AND merchant_name = ? AND amount = ?
        ''', (date, merchant, amount))
        result = cursor.fetchone()
        conn.close()

        return bool(result[0]) if result else None

    def delete_transaction_tracking(self, date: str, merchant: str, amount: float):
        """Remove tracking status for a specific transaction"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('''
            DELETE FROM transaction_tracking
            WHERE transaction_date = ? AND merchant_name = ? AND amount = ?
        ''', (date, merchant, amount))
        conn.commit()
        conn.close()

    def get_all_merchant_tracking(self) -> Dict[str, bool]:
        """Get all merchant tracking settings"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        cursor = conn.cursor()

        cursor.execute('SELECT merchant_name, is_tracked FROM merchant_tracking')
        results = cursor.fetchall()
        conn.close()

        return {row[0]: bool(row[1]) for row in results}
