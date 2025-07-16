#!/usr/bin/env python3
"""
Script to load menu items from menu.json into the database
"""
import json
import os
import sys
from pathlib import Path

# Add parent directory to path so we can import app modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.orm import Session
from dotenv import load_dotenv

from app.db.models import engine, Base, MenuItem
from app.db.crud import bulk_create_menu_items

# Load environment variables
load_dotenv()

def load_menu_from_json(json_file: str, db: Session):
    """
    Load menu items from a JSON file into the database
    
    Args:
        json_file: Path to the JSON file
        db: Database session
    """
    try:
        # Read JSON file
        with open(json_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # Extract menu items
        items = data.get('items', [])
        
        if not items:
            print("No menu items found in the JSON file.")
            return
        
        # Check if menu items already exist
        existing_count = db.query(MenuItem).count()
        if existing_count > 0:
            overwrite = input(f"Found {existing_count} existing menu items. Overwrite? (y/n): ")
            if overwrite.lower() != 'y':
                print("Operation cancelled.")
                return
            
            # Delete existing items
            db.query(MenuItem).delete()
            db.commit()
        
        # Add items to the database
        for item in items:
            menu_item = MenuItem(
                id=item['id'],
                name=item['name'],
                description=item.get('description', ''),
                price=item['price'],
                category=item['category'],
                available=1
            )
            db.add(menu_item)
        
        # Commit the changes
        db.commit()
        
        print(f"Successfully loaded {len(items)} menu items into the database.")
    
    except Exception as e:
        print(f"Error loading menu: {e}")
        db.rollback()

def main():
    """Main function"""
    # Create database tables if they don't exist
    Base.metadata.create_all(bind=engine)
    
    # Create a new database session
    db = Session(engine)
    
    try:
        # Get the path to the menu.json file
        menu_file = os.path.join(Path(__file__).resolve().parent.parent, 'menu.json')
        
        # Load menu items
        load_menu_from_json(menu_file, db)
    
    finally:
        # Close the database session
        db.close()

if __name__ == "__main__":
    main() 