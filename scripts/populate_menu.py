#!/usr/bin/env python3
import os
import sys
import json
from pathlib import Path

# Add parent directory to path so we can import app modules
sys.path.append(str(Path(__file__).parent.parent))

from app.db.models import SessionLocal, MenuItem
from sqlalchemy.exc import IntegrityError

def populate_menu():
    """Populate the database with sample menu items"""
    print("Populating database with sample menu items...")
    
    # Create a database session
    db = SessionLocal()
    
    # Check if menu items already exist
    existing_items = db.query(MenuItem).count()
    if existing_items > 0:
        print(f"{existing_items} menu items already exist in the database. Skipping...")
        db.close()
        return
    
    # Define sample menu items
    menu_items = [
        # Tacos
        {"name": "Taco de Carne Asada", "description": "Taco con carne asada, cebolla y cilantro", "price": 25.0, "category": "Tacos"},
        {"name": "Taco de Pollo", "description": "Taco con pollo, cebolla y cilantro", "price": 22.0, "category": "Tacos"},
        {"name": "Taco de Carnitas", "description": "Taco con carnitas, cebolla y cilantro", "price": 24.0, "category": "Tacos"},
        {"name": "Taco Vegetariano", "description": "Taco con frijoles, queso, lechuga y aguacate", "price": 20.0, "category": "Tacos"},
        
        # Burritos
        {"name": "Burrito de Carne Asada", "description": "Burrito con carne asada, frijoles, arroz y queso", "price": 85.0, "category": "Burritos"},
        {"name": "Burrito de Pollo", "description": "Burrito con pollo, frijoles, arroz y queso", "price": 80.0, "category": "Burritos"},
        {"name": "Burrito Vegetariano", "description": "Burrito con frijoles, arroz, queso y vegetales", "price": 75.0, "category": "Burritos"},
        
        # Quesadillas
        {"name": "Quesadilla de Queso", "description": "Tortilla con queso derretido", "price": 45.0, "category": "Quesadillas"},
        {"name": "Quesadilla de Pollo", "description": "Tortilla con queso derretido y pollo", "price": 55.0, "category": "Quesadillas"},
        {"name": "Quesadilla de Carne", "description": "Tortilla con queso derretido y carne asada", "price": 60.0, "category": "Quesadillas"},
        
        # Nachos
        {"name": "Nachos con Queso", "description": "Totopos con queso derretido y jalapeños", "price": 65.0, "category": "Nachos"},
        {"name": "Nachos Supremos", "description": "Totopos con queso, frijoles, guacamole, crema y jalapeños", "price": 85.0, "category": "Nachos"},
        
        # Enchiladas
        {"name": "Enchiladas de Pollo", "description": "Tres enchiladas de pollo con salsa roja o verde", "price": 90.0, "category": "Enchiladas"},
        {"name": "Enchiladas de Queso", "description": "Tres enchiladas de queso con salsa roja o verde", "price": 85.0, "category": "Enchiladas"},
        
        # Sopes
        {"name": "Sopes de Pollo", "description": "Dos sopes con pollo, frijoles, lechuga y queso", "price": 70.0, "category": "Sopes"},
        {"name": "Sopes de Carne", "description": "Dos sopes con carne asada, frijoles, lechuga y queso", "price": 75.0, "category": "Sopes"},
        
        # Postres
        {"name": "Churros", "description": "Cuatro churros con azúcar y canela", "price": 45.0, "category": "Postres"},
        {"name": "Flan", "description": "Flan casero con caramelo", "price": 40.0, "category": "Postres"},
        
        # Bebidas
        {"name": "Agua de Horchata", "description": "Vaso de agua de horchata", "price": 30.0, "category": "Bebidas"},
        {"name": "Agua de Jamaica", "description": "Vaso de agua de jamaica", "price": 30.0, "category": "Bebidas"},
        {"name": "Refresco", "description": "Coca-Cola, Sprite, Fanta", "price": 25.0, "category": "Bebidas"},
    ]
    
    # Insert menu items into the database
    try:
        for item in menu_items:
            menu_item = MenuItem(
                name=item["name"],
                description=item["description"],
                price=item["price"],
                category=item["category"],
                available=1
            )
            db.add(menu_item)
        
        db.commit()
        print(f"Successfully added {len(menu_items)} menu items to the database.")
    
    except IntegrityError as e:
        db.rollback()
        print(f"Error: {e}")
    
    finally:
        db.close()

if __name__ == "__main__":
    populate_menu() 