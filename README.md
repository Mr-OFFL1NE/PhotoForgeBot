# PhotoForgeBot

A Telegram AI photo editing bot that allows users to upload photos, request AI-powered edits, and receive the edited image after payment verification.

## Features

- User-friendly Telegram bot interface
- AI-powered photo editing via browser automation
- Secure payment processing with cryptocurrency
- Protected previews before payment
- Admin panel for monitoring and management
- Modular architecture for easy extension
- Dockerized for easy deployment

## Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/yourusername/PhotoForgeBot.git
   cd PhotoForgeBot
   ```

2. Create a `.env` file based on `.env.example` and fill in your credentials.

3. Build and run with Docker Compose:
   ```bash
   docker-compose up --build
   ```

4. Start the bot by sending `/start` to your Telegram bot.

## Configuration

Configure your bot in the `.env` file:

- `TELEGRAM_BOT_TOKEN`: Your Telegram bot token from BotFather
- Database configuration (for PostgreSQL or SQLite)
- Payment settings for cryptocurrency
- Preview image settings
- Admin IDs for accessing admin panel

## Development

To run the bot locally without Docker:

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Set up environment variables in `.env` file.

3. Run the bot:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

## Testing

Run tests with:
```bash
pytest tests/
```

## Contributing

Contributions are welcome! Please open an issue or submit a pull request.

## License

This project is licensed under the MIT License.