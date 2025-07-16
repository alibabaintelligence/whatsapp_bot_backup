from sqlalchemy.orm import Session
import json
from typing import Dict, List, Optional
from . import models

# User operations
def get_user_by_phone(db: Session, phone_number: str) -> models.User:
    return db.query(models.User).filter(models.User.phone_number == phone_number).first()

def create_user(db: Session, phone_number: str, name: Optional[str] = None) -> models.User:
    db_user: models.User = models.User(phone_number=phone_number, name=name)
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user

def get_or_create_user(db: Session, phone_number: str) -> models.User:
    user: models.User = get_user_by_phone(db, phone_number)
    if not user:
        user: models.User = create_user(db, phone_number)
    return user

# Order operations
def create_order(db: Session, user_id: int, items_dict: Dict, total: float) -> models.Order:
    items_json: str = json.dumps(items_dict)
    db_order: models.Order = models.Order(user_id=user_id, items=items_json, total=total)
    db.add(db_order)
    db.commit()
    db.refresh(db_order)
    return db_order

def get_order(db: Session, order_id: int) -> models.Order:
    return db.query(models.Order).filter(models.Order.id == order_id).first()

def update_order_status(db: Session, order_id: int, status: str) -> models.Order:
    db_order: models.Order = get_order(db, order_id)
    if db_order:
        db_order.status = status
        db.commit()
        db.refresh(db_order)
    return db_order

def get_user_orders(db: Session, user_id: int, skip: int = 0, limit: int = 100) -> List[models.Order]:
    return db.query(models.Order).filter(models.Order.user_id == user_id).offset(skip).limit(limit).all()

# Menu operations
def get_all_menu_items(db: Session, skip: int = 0, limit: int = 100) -> List[models.MenuItem]:
    return db.query(models.MenuItem).filter(models.MenuItem.available == 1).offset(skip).limit(limit).all()

def get_menu_items_by_category(db: Session, category: str) -> List[models.MenuItem]:
    return db.query(models.MenuItem).filter(models.MenuItem.category == category, models.MenuItem.available == 1).all()

def create_menu_item(db: Session, name: str, price: float, category: str, description: Optional[str] = None) -> models.MenuItem:
    db_item: models.MenuItem = models.MenuItem(name=name, price=price, category=category, description=description)
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item

def bulk_create_menu_items(db: Session, items: List[Dict]) -> List[models.MenuItem]:
    db_items: List[models.MenuItem] = []
    for item in items:
        db_item: models.MenuItem = models.MenuItem(
            name=item["name"],
            price=item["price"],
            category=item["category"],
            description=item.get("description")
        )
        db_items.append(db_item)
    
    db.add_all(db_items)
    db.commit()
    return db_items

# Session operations
def create_or_update_session(db: Session, user_id: int, context: Dict) -> models.Session:
    # First check if active session exists
    db_session = db.query(models.Session).filter(
        models.Session.user_id == user_id,
        models.Session.active == 1
    ).first()
    
    context_json = json.dumps(context)
    
    if db_session:
        # Update existing session
        db_session.context = context_json
        db.commit()
        db.refresh(db_session)
    else:
        # Create new session
        db_session: models.Session = models.Session(user_id=user_id, context=context_json)
        db.add(db_session)
        db.commit()
        db.refresh(db_session)
    
    return db_session

def get_active_session(db: Session, user_id: int) -> models.Session:
    return db.query(models.Session).filter(
        models.Session.user_id == user_id,
        models.Session.active == 1
    ).first()

def deactivate_session(db: Session, session_id: int) -> models.Session:
    db_session: models.Session = db.query(models.Session).filter(models.Session.id == session_id).first()
    if db_session:
        db_session.active = 0
        db.commit()
    return db_session 