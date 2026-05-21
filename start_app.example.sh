#!/bin/bash
# BudgetApp Startup Script

# Set your Gmail credentials here (required for email reports)
# See README.md for instructions on generating a Gmail App Password
export SMTP_USER="your-email@gmail.com"
export SMTP_PASSWORD="your-app-password"

# Start the Flask app
python3 app.py
