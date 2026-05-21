#!/usr/bin/env python3
"""
Migration script: Single-tag hierarchy system → Multi-tag flat system

This script:
1. Backs up the existing database
2. Creates new multi-tag tables
3. Migrates data from old tables (expanding parent-child relationships)
4. Renames old tables to *_backup
5. Validates the migration
"""
import sqlite3
import os
import shutil
from datetime import datetime
from typing import Set, Dict, List


class MultiTagMigration:
    """Handles migration from hierarchical single-tag to flat multi-tag system"""

    def __init__(self, db_path='data/tags.db'):
        self.db_path = db_path
        self.backup_path = None

    def backup_database(self):
        """Create a timestamped backup of the database"""
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"Database not found: {self.db_path}")

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        self.backup_path = f"{self.db_path}.backup_{timestamp}"
        shutil.copy2(self.db_path, self.backup_path)
        print(f"✓ Database backed up to: {self.backup_path}")

    def create_new_tables(self, conn):
        """Create new multi-tag tables"""
        cursor = conn.cursor()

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

        conn.commit()
        print("✓ Created new multi-tag tables with indices")

    def extract_all_tags(self, conn) -> Set[str]:
        """Extract all unique tag names from old tables"""
        cursor = conn.cursor()
        tags = set()

        # From merchant_tags
        try:
            cursor.execute('SELECT DISTINCT tag FROM merchant_tags')
            tags.update(row[0] for row in cursor.fetchall() if row[0])
        except sqlite3.OperationalError:
            pass  # Table doesn't exist

        # From transaction_tags
        try:
            cursor.execute('SELECT DISTINCT tag FROM transaction_tags')
            tags.update(row[0] for row in cursor.fetchall() if row[0])
        except sqlite3.OperationalError:
            pass

        # From tag_hierarchy (both child and parent)
        try:
            cursor.execute('SELECT DISTINCT child_tag FROM tag_hierarchy')
            tags.update(row[0] for row in cursor.fetchall() if row[0])

            cursor.execute('SELECT DISTINCT parent_tag FROM tag_hierarchy WHERE parent_tag IS NOT NULL')
            tags.update(row[0] for row in cursor.fetchall() if row[0])
        except sqlite3.OperationalError:
            pass

        print(f"✓ Found {len(tags)} unique tags")
        return tags

    def populate_tags_table(self, conn, tags: Set[str]) -> Dict[str, int]:
        """
        Populate tags table and return mapping of tag_name -> tag_id
        """
        cursor = conn.cursor()
        tag_id_map = {}

        for tag_name in sorted(tags):
            cursor.execute('INSERT INTO tags (name) VALUES (?)', (tag_name,))
            tag_id = cursor.lastrowid
            tag_id_map[tag_name] = tag_id

        conn.commit()
        print(f"✓ Populated tags table with {len(tags)} tags")
        return tag_id_map

    def get_tag_hierarchy(self, conn) -> Dict[str, str]:
        """
        Get child -> parent mapping from tag_hierarchy table
        """
        cursor = conn.cursor()
        hierarchy = {}

        try:
            cursor.execute('SELECT child_tag, parent_tag FROM tag_hierarchy WHERE parent_tag IS NOT NULL')
            for child, parent in cursor.fetchall():
                hierarchy[child] = parent
        except sqlite3.OperationalError:
            pass  # Table doesn't exist

        return hierarchy

    def get_tags_for_item(self, tag_name: str, hierarchy: Dict[str, str]) -> List[str]:
        """
        Get list of tags to apply (child + parent if exists)
        """
        tags = [tag_name]

        # Add parent if exists
        if tag_name in hierarchy:
            parent = hierarchy[tag_name]
            if parent:
                tags.append(parent)

        return tags

    def migrate_merchant_tags(self, conn, tag_id_map: Dict[str, int], hierarchy: Dict[str, str]):
        """
        Migrate merchant tags from single-tag to multi-tag system
        Expands parent-child relationships
        """
        cursor = conn.cursor()

        try:
            cursor.execute('SELECT merchant_name, tag FROM merchant_tags')
            merchant_tags = cursor.fetchall()
        except sqlite3.OperationalError:
            print("! No merchant_tags table found, skipping")
            return

        assignments_count = 0
        for merchant_name, tag in merchant_tags:
            if not tag:
                continue

            # Get all tags to apply (tag + parent if exists)
            tags_to_apply = self.get_tags_for_item(tag, hierarchy)

            for tag_name in tags_to_apply:
                if tag_name in tag_id_map:
                    cursor.execute('''
                        INSERT OR IGNORE INTO merchant_tag_assignments (merchant_name, tag_id)
                        VALUES (?, ?)
                    ''', (merchant_name, tag_id_map[tag_name]))
                    assignments_count += 1

        conn.commit()
        print(f"✓ Migrated {len(merchant_tags)} merchants → {assignments_count} tag assignments")

    def migrate_transaction_tags(self, conn, tag_id_map: Dict[str, int], hierarchy: Dict[str, str]):
        """
        Migrate transaction tags from single-tag to multi-tag system
        Expands parent-child relationships
        """
        cursor = conn.cursor()

        try:
            cursor.execute('SELECT transaction_date, merchant_name, amount, tag FROM transaction_tags')
            transaction_tags = cursor.fetchall()
        except sqlite3.OperationalError:
            print("! No transaction_tags table found, skipping")
            return

        assignments_count = 0
        for date, merchant, amount, tag in transaction_tags:
            if not tag:
                continue

            # Get all tags to apply (tag + parent if exists)
            tags_to_apply = self.get_tags_for_item(tag, hierarchy)

            for tag_name in tags_to_apply:
                if tag_name in tag_id_map:
                    cursor.execute('''
                        INSERT OR IGNORE INTO transaction_tag_assignments
                        (transaction_date, merchant_name, amount, tag_id)
                        VALUES (?, ?, ?, ?)
                    ''', (date, merchant, amount, tag_id_map[tag_name]))
                    assignments_count += 1

        conn.commit()
        print(f"✓ Migrated {len(transaction_tags)} transactions → {assignments_count} tag assignments")

    def rename_old_tables(self, conn):
        """Rename old tables to *_backup"""
        cursor = conn.cursor()

        # Get list of existing tables
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]

        old_tables = ['merchant_tags', 'transaction_tags', 'tag_hierarchy']
        renamed_count = 0

        for table in old_tables:
            if table in tables:
                backup_name = f"{table}_backup"
                cursor.execute(f"ALTER TABLE {table} RENAME TO {backup_name}")
                renamed_count += 1
                print(f"  - Renamed {table} → {backup_name}")

        conn.commit()
        print(f"✓ Renamed {renamed_count} old tables to *_backup")

    def validate_migration(self, conn):
        """Validate migration was successful"""
        cursor = conn.cursor()

        # Check new tables exist
        cursor.execute('''
            SELECT name FROM sqlite_master
            WHERE type='table' AND name IN ('tags', 'merchant_tag_assignments', 'transaction_tag_assignments')
        ''')
        new_tables = [row[0] for row in cursor.fetchall()]

        if len(new_tables) != 3:
            raise Exception(f"Migration validation failed: Expected 3 new tables, found {len(new_tables)}")

        # Count records in new tables
        cursor.execute('SELECT COUNT(*) FROM tags')
        tags_count = cursor.fetchone()[0]

        cursor.execute('SELECT COUNT(*) FROM merchant_tag_assignments')
        merchant_assignments = cursor.fetchone()[0]

        cursor.execute('SELECT COUNT(*) FROM transaction_tag_assignments')
        transaction_assignments = cursor.fetchone()[0]

        print("\n✓ Migration validation passed:")
        print(f"  - Tags: {tags_count}")
        print(f"  - Merchant tag assignments: {merchant_assignments}")
        print(f"  - Transaction tag assignments: {transaction_assignments}")

        return True

    def run(self):
        """Execute the complete migration"""
        print("=" * 60)
        print("Multi-Tag System Migration")
        print("=" * 60)
        print()

        # Step 1: Backup
        print("[1/7] Creating backup...")
        self.backup_database()
        print()

        # Connect to database
        conn = sqlite3.connect(self.db_path)

        try:
            # Step 2: Create new tables
            print("[2/7] Creating new multi-tag tables...")
            self.create_new_tables(conn)
            print()

            # Step 3: Extract all tags
            print("[3/7] Extracting all unique tags...")
            all_tags = self.extract_all_tags(conn)
            print()

            # Step 4: Populate tags table
            print("[4/7] Populating tags table...")
            tag_id_map = self.populate_tags_table(conn, all_tags)
            print()

            # Step 5: Get hierarchy and migrate
            print("[5/7] Migrating merchant tags...")
            hierarchy = self.get_tag_hierarchy(conn)
            if hierarchy:
                print(f"  - Found {len(hierarchy)} parent-child relationships")
            self.migrate_merchant_tags(conn, tag_id_map, hierarchy)
            print()

            print("[6/7] Migrating transaction tags...")
            self.migrate_transaction_tags(conn, tag_id_map, hierarchy)
            print()

            # Step 6: Rename old tables
            print("[7/7] Renaming old tables to *_backup...")
            self.rename_old_tables(conn)
            print()

            # Validate
            print("Validating migration...")
            self.validate_migration(conn)
            print()

            print("=" * 60)
            print("✓ Migration completed successfully!")
            print("=" * 60)
            print()
            print(f"Backup location: {self.backup_path}")
            print()
            print("To rollback, restore the backup:")
            print(f"  cp {self.backup_path} {self.db_path}")

        except Exception as e:
            conn.rollback()
            print()
            print("=" * 60)
            print("✗ Migration failed!")
            print("=" * 60)
            print(f"Error: {e}")
            print()
            print("Database has been rolled back.")
            print(f"Original backup is safe at: {self.backup_path}")
            raise

        finally:
            conn.close()


def main():
    """Main entry point"""
    migration = MultiTagMigration('data/tags.db')
    migration.run()


if __name__ == '__main__':
    main()
