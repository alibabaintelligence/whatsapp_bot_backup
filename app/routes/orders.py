from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Dict, Optional
import json

from app.db import crud, models
from app.db.models import get_db

router = APIRouter(prefix="/orders", tags=["orders"])

@router.get("/")
async def get_orders(
    skip: int = 0, 
    limit: int = 100, 
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Get all orders with optional filtering by status"""
    # Query for orders (could add filtering by status here)
    orders = db.query(models.Order).offset(skip).limit(limit).all()
    
    # Convert to response format
    result = []
    for order in orders:
        # Parse the JSON items string
        items = order.get_items_as_dict()
        
        # Add to result
        result.append({
            "id": order.id,
            "user_id": order.user_id,
            "items": items,
            "total": order.total,
            "status": order.status,
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat() if order.updated_at else None
        })
    
    return result

@router.get("/{order_id}")
async def get_order(order_id: int, db: Session = Depends(get_db)):
    """Get a specific order by ID"""
    order = crud.get_order(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    
    # Parse the JSON items string
    items = order.get_items_as_dict()
    
    return {
        "id": order.id,
        "user_id": order.user_id,
        "items": items,
        "total": order.total,
        "status": order.status,
        "created_at": order.created_at.isoformat(),
        "updated_at": order.updated_at.isoformat() if order.updated_at else None
    }

@router.put("/{order_id}/status")
async def update_order_status(order_id: int, status: str, db: Session = Depends(get_db)):
    """Update the status of an order"""
    # Validate status
    valid_statuses = ["pending", "confirmed", "preparing", "ready", "delivered", "cancelled"]
    if status not in valid_statuses:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {', '.join(valid_statuses)}")
    
    # Update order status
    order = crud.update_order_status(db, order_id, status)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    
    return {"message": f"Order {order_id} status updated to {status}"}

@router.get("/user/{user_id}")
async def get_user_orders(user_id: int, db: Session = Depends(get_db)):
    """Get all orders for a specific user"""
    orders = crud.get_user_orders(db, user_id)
    
    # Convert to response format
    result = []
    for order in orders:
        # Parse the JSON items string
        items = order.get_items_as_dict()
        
        # Add to result
        result.append({
            "id": order.id,
            "user_id": order.user_id,
            "items": items,
            "total": order.total,
            "status": order.status,
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat() if order.updated_at else None
        })
    
    return result 