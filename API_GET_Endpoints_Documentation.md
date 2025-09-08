# WhatsApp Multi-Restaurant Bot API - GET Endpoints Documentation

**Base URL:** `https://whatsapp-multi-restaurant-bot.fly.dev/`

## Overview

This API provides GET endpoints for managing menus, schedules, and agent controls for the Multi-Restaurant WhatsApp OrderBot platform. The system currently supports two restaurants:

- **Rocket Pizza Co** (`rocket_pizza`)
- **Todo Empanadas** (`todo_empanadas`)

---

## 🍽️ Menu Endpoints

### Get Todo Empanadas Menu

**Endpoint:** `GET /menu/todo_empanadas`

**Description:** Retrieves the current menu data for Todo Empanadas restaurant.

**Response:**
```json
{
  "restaurant_id": "todo_empanadas",
  "restaurant_name": "Todo Empanadas",
  "categories": [
    {
      "name": "Combos",
      "id": "combos",
      "items": [
        {
          "id": "combo_1",
          "name": "Combo Familiar",
          "price": 250
        }
      ]
    }
  ],
  "modifiers": [
    {
      "id": "soda",
      "name": "Refresco",
      "options": [
        {"id": "coca_cola", "name": "Coca Cola"},
        {"id": "sprite", "name": "Sprite"}
      ]
    }
  ]
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/menu/todo_empanadas"
```

---

## 📅 Schedule Endpoints

### Get Restaurant Schedule

**Endpoint:** `GET /webhook/restaurants/{restaurant_id}/schedule`

**Description:** Retrieves the current operating hours schedule and agent status for a specific restaurant.

**Parameters:**
- `restaurant_id` (path): Restaurant identifier (`rocket_pizza` or `todo_empanadas`)

**Response:**
```json
{
  "status": "success",
  "restaurant_id": "rocket_pizza",
  "restaurant_name": "Rocket Pizza Co",
  "timezone": "America/Mexico_City",
  "schedule": {
    "monday": {
      "start": "12:00",
      "end": "22:00"
    },
    "tuesday": {
      "start": "12:00",
      "end": "22:00"
    },
    "wednesday": {
      "start": "12:00",
      "end": "22:00"
    },
    "thursday": {
      "start": "12:00",
      "end": "22:00"
    },
    "friday": {
      "start": "12:00",
      "end": "22:00"
    },
    "saturday": {
      "start": "12:00",
      "end": "22:00"
    },
    "sunday": {
      "start": "12:00",
      "end": "22:00"
    }
  },
  "agent_on_service": true,
  "store_open": true,
  "agent_is_active": true,
  "current_time": "2024-01-15T14:30:00.000Z",
  "formatted_hours": "Monday: 12:00-22:00, Tuesday: 12:00-22:00"
}
```

**Response Fields:**
- `schedule`: Operating hours for each day of the week
- `agent_on_service`: Whether the agent is manually enabled/disabled
- `store_open`: Whether the restaurant is currently open based on operating hours
- `agent_is_active`: Final status - agent is active only if both `agent_on_service` AND `store_open` are true
- `formatted_hours`: Human-readable formatted operating hours

**Examples:**
```bash
# Get Rocket Pizza schedule
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/rocket_pizza/schedule"

# Get Todo Empanadas schedule
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/schedule"
```

---

## 🤖 Agent Control Endpoints

### Get Restaurant Agent Status

**Endpoint:** `GET /webhook/restaurants/{restaurant_id}/status`

**Description:** Retrieves the current agent status for a specific restaurant, including whether the agent is manually enabled, if the store is open, and the final active status.

**Parameters:**
- `restaurant_id` (path): Restaurant identifier (`rocket_pizza` or `todo_empanadas`)

**Response:**
```json
{
  "restaurant_id": "rocket_pizza",
  "restaurant_name": "Rocket Pizza Co",
  "agent_on_service": true,
  "store_open": true,
  "agent_is_active": true,
  "current_time": "2024-01-15T14:30:00.000Z",
  "timezone": "America/Mexico_City",
  "operating_hours": {
    "monday": {"open": "12:00", "close": "22:00"},
    "tuesday": {"open": "12:00", "close": "22:00"}
  },
  "formatted_hours": "Monday: 12:00-22:00, Tuesday: 12:00-22:00"
}
```

**Status Fields:**
- `agent_on_service`: Whether the agent is manually enabled/disabled
- `store_open`: Whether the restaurant is currently open based on operating hours
- `agent_is_active`: Final status - agent is active only if both `agent_on_service` AND `store_open` are true

**Examples:**
```bash
# Get Rocket Pizza agent status
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/rocket_pizza/status"

# Get Todo Empanadas agent status
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/status"
```

### Get Restaurant Cancellation Timeout

**Endpoint:** `GET /webhook/restaurants/{restaurant_id}/cancellation-timeout`

**Description:** Retrieves the current cancellation timeout setting for a specific restaurant.

**Parameters:**
- `restaurant_id` (path): Restaurant identifier (`rocket_pizza` or `todo_empanadas`)

**Response:**
```json
{
  "status": "success",
  "restaurant_id": "rocket_pizza",
  "restaurant_name": "Rocket Pizza Co",
  "max_cancellation_minutes": 30,
  "description": "Orders can be cancelled within 30 minutes of being placed"
}
```

**Examples:**
```bash
# Get Rocket Pizza cancellation timeout
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/rocket_pizza/cancellation-timeout"

# Get Todo Empanadas cancellation timeout
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/cancellation-timeout"
```

---

## 🏥 System Status Endpoints

### Get System Status

**Endpoint:** `GET /`

**Description:** Retrieves the overall system status and available restaurants.

**Response:**
```json
{
  "message": "Multi-Restaurant WhatsApp OrderBot API",
  "status": "online",
  "version": "v3.0.0 | Multi-Restaurant Platform",
  "restaurants": ["Rocket Pizza Co", "Todo Empanadas"],
  "webhook_version": "v3",
  "features": [
    "Multi-restaurant support",
    "Dynamic instruction building",
    "Voice agent patterns",
    "Restaurant-specific POS integration",
    "Session persistence",
    "Conversation history tracking"
  ]
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/"
```

### Health Check

**Endpoint:** `GET /health`

**Description:** Health check endpoint for deployment monitoring.

**Response:**
```json
{
  "status": "healthy",
  "service": "Multi-Restaurant WhatsApp OrderBot",
  "architecture": "Voice-Agent-Adapted",
  "webhook_version": "v3",
  "total_restaurants": 2,
  "configured_restaurants": ["rocket_pizza", "todo_empanadas"],
  "timestamp": "2024-01-15T14:30:00.000Z"
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/health"
```

---

## 📋 Available Restaurant IDs

| Restaurant ID | Restaurant Name | Phone Number ID |
|---------------|-----------------|-----------------|
| `rocket_pizza` | Rocket Pizza Co | 635198926354583 |
| `todo_empanadas` | Todo Empanadas | 569247016266969 |

---

## 🔧 Error Responses

All endpoints return appropriate HTTP status codes:

- **200 OK**: Successful request
- **404 Not Found**: Restaurant not found
- **500 Internal Server Error**: Server error

**Error Response Format:**
```json
{
  "status": "error",
  "message": "Error description"
}
```

---

## 📝 Notes

- All timestamps are in ISO 8601 format
- Timezone is set to `America/Mexico_City` by default
- Agent status combines manual settings with operating hours
- Menu data is loaded from JSON files and cached in memory
- The system supports real-time status updates without requiring restarts
