# WhatsApp OrderBot

A conversational food ordering bot for WhatsApp built with FastAPI and OpenAI GPT. The bot allows customers to place orders in Spanish through WhatsApp, with a modular design that can be extended to support voice ordering via Twilio.

## Features

- 💬 WhatsApp Business API integration for messaging
- 🤖 GPT-4 mini integration for natural language understanding
- 🌮 Menu management with categories and items
- 📊 Order tracking and management
- 🗄️ SQLite database (can be migrated to PostgreSQL)
- 🌐 Spanish-first conversation

## Project Structure

```
whatsapp-orderbot/
│
├── app/
│   ├── main.py               # FastAPI entrypoint
│   ├── routes/
│   │   ├── webhook.py        # WhatsApp webhook handler
│   │   └── orders.py         # Order management endpoints
│   ├── services/
│   │   ├── openai.py         # GPT integration
│   │   └── whatsapp.py       # WhatsApp API helper
│   ├── db/
│   │   ├── models.py         # Database models
│   │   └── crud.py           # Database operations
│   └── utils/
│       ├── session.py        # Conversation session utilities
│       └── prompts.py        # GPT prompt templates
│
├── menu.json                 # Sample menu data
├── requirements.txt          # Dependencies
├── .env.example              # Environment variables template
├── fly.toml                  # Fly.io configuration
└── README.md                 # This file
```

## Setup

### Prerequisites

- Python 3.8+
- WhatsApp Business Account and API access
- OpenAI API key

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/yourusername/whatsapp-orderbot.git
   cd whatsapp-orderbot
   ```

2. Create a virtual environment:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Create a `.env` file based on `.env.example`:
   ```bash
   cp .env.example .env
   ```

5. Edit the `.env` file with your API keys and configuration:
   ```
   OPENAI_API_KEY=your_openai_api_key
   WHATSAPP_ACCESS_TOKEN=your_whatsapp_access_token
   WHATSAPP_PHONE_NUMBER_ID=your_whatsapp_phone_number_id
   WHATSAPP_VERIFY_TOKEN=your_webhook_verify_token
   ```

### Running the Application

Start the FastAPI server:

```bash
uvicorn app.main:app --reload
```

The API will be available at `http://localhost:8000`.

### Setting Up Webhooks

To receive messages from WhatsApp, you need to:

1. Make your server publicly accessible (use ngrok or deploy to a hosting service)
2. Register your webhook URL with Meta on the WhatsApp Business Platform:
   - Webhook URL: `https://your-domain.com/webhook`
   - Verify Token: The value you set in `WHATSAPP_VERIFY_TOKEN`
   - Subscribe to `messages` events

## Deployment

### Deploying to Fly.io

1. Install the Fly CLI:
   ```bash
   curl -L https://fly.io/install.sh | sh
   ```

2. Log in to Fly:
   ```bash
   fly auth login
   ```

3. Launch the application:
   ```bash
   fly launch
   ```

4. Set your secrets:
   ```bash
   fly secrets set OPENAI_API_KEY=your_openai_api_key WHATSAPP_ACCESS_TOKEN=your_whatsapp_access_token ...
   ```

5. Deploy updates:
   ```bash
   fly deploy
   ```

## Adding Menu Items

You can add menu items by:

1. Editing the `menu.json` file
2. Running a script to load the menu into the database:
   ```bash
   python scripts/load_menu.py
   ```

## Future Extensions

- Admin dashboard for order management
- Support for Twilio Voice for phone ordering
- Multi-language support
- Order analytics and reporting

## License

MIT 