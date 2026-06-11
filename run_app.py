#!/usr/bin/env python3
"""
Entry point for Uhuru Mailer 2026 - Standalone Executable
"""

import os
import sys
import webbrowser
import threading
import time

# Add the current directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Import the Flask app
from simple_web_ui import app, find_free_port

def open_browser(port):
    """Open browser after a short delay"""
    time.sleep(2)
    webbrowser.open(f'http://localhost:{port}')

if __name__ == '__main__':
    # Find a free port
    port = find_free_port()
    
    # Open browser automatically
    threading.Thread(target=open_browser, args=(port,), daemon=True).start()
    
    # Run the app
    print("=" * 60)
    print("Uhuru Mailer 2026 - Starting...")
    print("=" * 60)
    print(f"Application running at: http://localhost:{port}")
    print("Press Ctrl+C to stop the application")
    print("=" * 60)
    
    app.run(host='127.0.0.1', port=port, debug=False, threaded=True)