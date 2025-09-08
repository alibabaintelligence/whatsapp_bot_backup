# Todo Empanadas - Session Management API Documentation

**Base URL:** `https://whatsapp-multi-restaurant-bot.fly.dev/`

## Overview

This API provides endpoints for managing WhatsApp conversation sessions specifically for **Todo Empanadas** restaurant. These endpoints allow you to view, manage, and delete customer conversation sessions.

**Restaurant Details:**
- **Restaurant ID:** `todo_empanadas`
- **Restaurant Name:** Todo Empanadas
- **Phone Number ID:** `569247016266969`

---

## 📋 Session Management Endpoints

### Get All Conversations

**Endpoint:** `GET /webhook/conversations`

**Description:** Retrieves all active conversations across all restaurants.

**Response:**
```json
{
  "status": "success",
  "total_conversations": 2,
  "conversations": [
    {
      "session_key": "+528123456789:569247016266969",
      "phone_number": "+528123456789",
      "restaurant": "Todo Empanadas",
      "last_activity": "2024-01-15T14:30:00.000Z",
      "order_state": {
        "items_count": 2,
        "items": [
          {
            "id": "combo_1",
            "name": "Combo Familiar",
            "quantity": 1,
            "price": 250
          }
        ],
        "customer_name": "Juan Pérez",
        "order_total": 250.0
      },
      "conversation_log": [
        {
          "timestamp": "2024-01-15T14:30:00.000Z",
          "speaker": "user",
          "message": "Hola, quiero pedir un combo"
        }
      ]
    }
  ]
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/conversations"
```

---

### Get Conversations by Restaurant

**Endpoint:** `GET /webhook/restaurants/todo_empanadas/conversations`

**Description:** Retrieves all active conversations specifically for Todo Empanadas.

**Response:**
```json
{
  "status": "success",
  "restaurant": "Todo Empanadas",
  "restaurant_id": "todo_empanadas",
  "total_conversations": 1,
  "conversations": [
    {
      "session_key": "+528123456789:569247016266969",
      "phone_number": "+528123456789",
      "restaurant": "Todo Empanadas",
      "restaurant_id": "todo_empanadas",
      "last_activity": "2024-01-15T14:30:00.000Z",
      "order_state": {
        "items_count": 2,
        "items": [
          {
            "id": "combo_1",
            "name": "Combo Familiar",
            "quantity": 1,
            "price": 250
          }
        ],
        "customer_name": "Juan Pérez",
        "order_type": "delivery",
        "delivery_address": "Av. Constitución 123",
        "order_total": 250.0
      },
      "conversation_log": [
        {
          "timestamp": "2024-01-15T14:30:00.000Z",
          "speaker": "user",
          "message": "Hola, quiero pedir un combo"
        }
      ]
    }
  ]
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/conversations"
```

---

### Get Conversation by Phone Number

**Endpoint:** `GET /webhook/conversations/{phone_number}`

**Description:** Retrieves conversation details for a specific phone number across all restaurants.

**Parameters:**
- `phone_number` (path): Customer phone number (e.g., `+528123456789`)

**Response:**
```json
{
  "status": "success",
  "phone_number": "+528123456789",
  "restaurants_with_conversations": ["Todo Empanadas"],
  "sessions": {
    "Todo Empanadas": {
      "session_key": "+528123456789:569247016266969",
      "session_data": {
        "last_activity": "2024-01-15T14:30:00.000Z",
        "call_state": {
          "user_name": "Juan Pérez",
          "items": [
            {
              "id": "combo_1",
              "name": "Combo Familiar",
              "quantity": 1,
              "price": 250
            }
          ],
          "order_total": 250.0
        }
      }
    }
  }
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/conversations/+528123456789"
```

---

### Get Conversation Tool History

**Endpoint:** `GET /webhook/conversations/{phone_number}/tools`

**Description:** Retrieves detailed tool call history for a specific phone number.

**Parameters:**
- `phone_number` (path): Customer phone number (e.g., `+528123456789`)

**Response:**
```json
{
  "status": "success",
  "phone_number": "+528123456789",
  "tool_calls": [
    {
      "timestamp": "2024-01-15T14:30:00.000Z",
      "tool": "add_item_to_order",
      "args": {
        "item_id": "combo_1",
        "quantity": 1
      },
      "result": "Added Combo Familiar to order"
    }
  ]
}
```

**Example:**
```bash
curl -X GET "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/conversations/+528123456789/tools"
```

---

## 🗑️ Session Deletion Endpoints

### Delete Specific Conversation

**Endpoint:** `DELETE /webhook/restaurants/todo_empanadas/conversations/{phone_number}`

**Description:** Deletes a specific conversation for a customer in Todo Empanadas.

**Parameters:**
- `phone_number` (path): Customer phone number (e.g., `+528123456789`)

**Response:**
```json
{
  "status": "success",
  "restaurant": "Todo Empanadas",
  "restaurant_id": "todo_empanadas",
  "phone_number": "+528123456789",
  "deleted_session": "+528123456789:569247016266969"
}
```

**Example:**
```bash
curl -X DELETE "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/conversations/+528123456789"
```

---

### Delete All Todo Empanadas Conversations

**Endpoint:** `DELETE /webhook/restaurants/todo_empanadas/conversations`

**Description:** Deletes ALL conversations for Todo Empanadas restaurant.

**Response:**
```json
{
  "status": "success",
  "restaurant": "Todo Empanadas",
  "restaurant_id": "todo_empanadas",
  "deleted_sessions": [
    "+528123456789:569247016266969",
    "+528987654321:569247016266969"
  ],
  "deleted_count": 2
}
```

**Example:**
```bash
curl -X DELETE "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/restaurants/todo_empanadas/conversations"
```

---

### Delete All Conversations for Phone Number

**Endpoint:** `DELETE /webhook/conversations/{phone_number}`

**Description:** Deletes all conversations for a specific phone number across all restaurants.

**Parameters:**
- `phone_number` (path): Customer phone number (e.g., `+528123456789`)

**Response:**
```json
{
  "status": "success",
  "deleted_sessions": [
    "+528123456789:569247016266969"
  ],
  "deleted_count": 1
}
```

**Example:**
```bash
curl -X DELETE "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/conversations/+528123456789"
```

---

### Delete ALL Conversations (Use with Caution!)

**Endpoint:** `DELETE /webhook/conversations`

**Description:** Deletes ALL conversations across ALL restaurants. **Use with extreme caution!**

**Response:**
```json
{
  "status": "success",
  "deleted_sessions": [
    "+528123456789:569247016266969",
    "+528987654321:635198926354583"
  ],
  "deleted_count": 2
}
```

**Example:**
```bash
curl -X DELETE "https://whatsapp-multi-restaurant-bot.fly.dev/webhook/conversations"
```

---

## 📱 Phone Number Format

**Important:** All phone numbers should be in international format with country code:

- ✅ **Correct:** `+528123456789`
- ❌ **Incorrect:** `8123456789`, `528123456789`

---

## 🔧 Error Responses

All endpoints return appropriate HTTP status codes:

- **200 OK**: Successful request
- **404 Not Found**: Conversation or restaurant not found
- **500 Internal Server Error**: Server error

**Error Response Format:**
```json
{
  "status": "error",
  "message": "Error description"
}
```

---

## 📝 Session Data Structure

Each conversation session contains:

- **Session Key**: `{phone_number}:{restaurant_phone_id}`
- **Order State**: Current items, customer info, totals
- **Conversation Log**: All messages exchanged
- **Tool History**: Actions performed by the system
- **Last Activity**: Timestamp of last interaction

---

## 🎯 Use Cases

### Customer Support
- View customer conversation history
- Check current order status
- Understand customer context

### Session Management
- Clear stuck conversations
- Reset customer sessions
- Clean up old sessions

### Debugging
- Review tool call history
- Analyze conversation flow
- Troubleshoot issues

---

## ⚠️ Important Notes

- **Session Persistence**: Sessions are automatically saved and restored
- **Phone Number Normalization**: Phone numbers are normalized for consistent storage
- **Restaurant Isolation**: Each restaurant's conversations are isolated
- **Deletion is Permanent**: Deleted sessions cannot be recovered
- **Use Caution**: Always verify phone numbers before deletion
