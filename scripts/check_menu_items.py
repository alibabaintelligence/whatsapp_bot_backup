#!/usr/bin/env python3
"""
Script to check if menu items can be accessed from the database
"""
import sys
from pathlib import Path

# Add parent directory to path so we can import app modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.orm import Session
from app.db.models import engine, MenuItem

def main():
    """Check menu items in the database"""
    # Create a new database session
    db = Session(engine)
    
    try:
        # Get all menu items
        menu_items = db.query(MenuItem).all()
        
        # Print count
        print(f"Found {len(menu_items)} menu items in the database.")
        
        # Print first 5 items for verification
        print("\nSample items:")
        for item in menu_items[:5]:
            print(f"ID: {item.id}, Name: {item.name}, Price: ${item.price}, Category: {item.category}")
    
    finally:
        # Close the database session
        db.close()

if __name__ == "__main__":
    main() 