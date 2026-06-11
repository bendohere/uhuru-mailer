#!/usr/bin/env python3
"""
Simple Flask Web UI for Uhuru Mailer 2026 - Fixed Version with SOCKS5 Proxy Support
"""

from flask import (Flask, Response, render_template_string, request, redirect,
                   url_for, flash, jsonify, get_flashed_messages, stream_with_context)
import os
import sys
import threading
import time
import json
import csv
import uuid
from datetime import datetime
from pathlib import Path
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import configparser
import socket
import random

# Add the current directory to Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# SOCKS5/PySocks import with fallback
try:
    import socks
    PYSOCKS_AVAILABLE = True
except ImportError:
    PYSOCKS_AVAILABLE = False
    print("Warning: PySocks not installed. SOCKS5 proxy support unavailable. Install with: pip install pysocks")

try:
    import anthropic as _anthropic
    CLAUDE_AVAILABLE = True
except ImportError:
    CLAUDE_AVAILABLE = False

import tracker as _tracker

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "uhuru_mailer_secret_key_2026")

# Public base URL for tracking pixels/clicks. Set to your server's domain in production.
# e.g.  export TRACKING_BASE_URL=https://mail.yourdomain.com
TRACKING_BASE_URL = os.environ.get("TRACKING_BASE_URL", "").rstrip("/")

_tracker.init_db()

# Global variables for mailer status
mailer_status = {
    "running": False,
    "progress": 0,
    "total": 0,
    "success": 0,
    "failed": 0,
    "skipped": 0,
    "rate_limited": 0,
    "current_recipient": "",
    "start_time": None,
    "logs": [],
    "campaigns": [],
    "current_campaign": None,
    "sending_rate": 0,
    "errors": [],
    "stop_requested": False
}

# Campaign history
campaign_history = []


def _parse_config_to_dict():
    """Parse config.ini into structured dict for the config form."""
    cfg = configparser.ConfigParser()
    cfg.read('config.ini')

    result = {
        'basics': {
            'from_name': cfg.get('BASICS', 'FromName', fallback=''),
            'subject': cfg.get('BASICS', 'Subject', fallback=''),
            'delay': cfg.get('BASICS', 'DelayInSeconds', fallback='1'),
            'emails_per_smtp': cfg.get('BASICS', 'emailsPerSmtp', fallback='50'),
            'smtp_rotation': cfg.getboolean('BASICS', 'smtpRotation', fallback=True),
        },
        'smtp_servers': [],
        'socks5': {
            'enabled': cfg.getboolean('SOCKS5', 'enabled', fallback=False),
            'host': cfg.get('SOCKS5', 'host', fallback='127.0.0.1'),
            'port': cfg.get('SOCKS5', 'port', fallback='1080'),
            'user': cfg.get('SOCKS5', 'user', fallback=''),
            'password': cfg.get('SOCKS5', 'pass', fallback=''),
        },
    }

    i = 1
    while cfg.has_section(f'SMTP.{i}'):
        sec = f'SMTP.{i}'
        result['smtp_servers'].append({
            'num': i,
            'enabled': cfg.getboolean(sec, 'enabled', fallback=True),
            'host': cfg.get(sec, 'host', fallback=''),
            'port': cfg.get(sec, 'port', fallback='587'),
            'secure': cfg.getboolean(sec, 'secure', fallback=True),
            'user': cfg.get(sec, 'user', fallback=''),
            'password': cfg.get(sec, 'pass', fallback=''),
            'from_email': cfg.get(sec, 'fromEmail', fallback=''),
        })
        i += 1

    if not result['smtp_servers']:
        result['smtp_servers'].append({
            'num': 1, 'enabled': True, 'host': '', 'port': '587',
            'secure': True, 'user': '', 'password': '', 'from_email': '',
        })

    return result


def _build_ini_from_form(form):
    """Build INI config string from POSTed form data."""
    lines = ['[BASICS]']
    lines.append(f"smtpRotation = {'true' if form.get('basics_smtp_rotation') else 'false'}")
    lines.append(f"emailsPerSmtp = {form.get('basics_emails_per_smtp', '50')}")
    lines.append(f"SendingSpeed = 50")
    lines.append(f"DelayInSeconds = {form.get('basics_delay', '1')}")
    lines.append(f"RandomSubject = false")
    lines.append(f"FromName = {form.get('basics_from_name', '')}")
    lines.append(f"Subject = {form.get('basics_subject', '')}")
    lines.append('')

    count = int(form.get('smtp_count', '1'))
    for i in range(1, count + 1):
        lines.append(f'[SMTP.{i}]')
        lines.append(f"enabled = {'true' if form.get(f'smtp_{i}_enabled') else 'false'}")
        lines.append(f"host = {form.get(f'smtp_{i}_host', '')}")
        lines.append(f"port = {form.get(f'smtp_{i}_port', '587')}")
        lines.append(f"secure = {'true' if form.get(f'smtp_{i}_secure') else 'false'}")
        lines.append(f"user = {form.get(f'smtp_{i}_user', '')}")
        lines.append(f"pass = {form.get(f'smtp_{i}_password', '')}")
        lines.append(f"fromEmail = {form.get(f'smtp_{i}_from_email', '')}")
        lines.append(f"allowPooling = true")
        lines.append('')

    lines.append('[SOCKS5]')
    lines.append(f"enabled = {'true' if form.get('socks5_enabled') else 'false'}")
    lines.append(f"host = {form.get('socks5_host', '127.0.0.1')}")
    lines.append(f"port = {form.get('socks5_port', '1080')}")
    lines.append(f"user = {form.get('socks5_user', '')}")
    lines.append(f"pass = {form.get('socks5_password', '')}")

    return '\n'.join(lines)

class UhuruMailer2026:
    """Fixed version of the mailer class with SOCKS5 proxy support"""
    
    def __init__(self, config_file='config.ini'):
        self.config_file = config_file
        self.config = configparser.ConfigParser()
        self.config.read(config_file)
        self.smtp_servers = []
        self.socks_config = {}
        self._load_smtp_servers()
        self._load_socks_config()
        
    def _load_socks_config(self):
        """Load SOCKS5 proxy configuration from config"""
        self.socks_config = {
            'enabled': self.config.getboolean('SOCKS5', 'enabled', fallback=False),
            'host': self.config.get('SOCKS5', 'host', fallback='127.0.0.1'),
            'port': self.config.getint('SOCKS5', 'port', fallback=1080),
            'user': self.config.get('SOCKS5', 'user', fallback=None),
            'pass': self.config.get('SOCKS5', 'pass', fallback=None)
        }
        
        # Update user/pass to None if empty strings
        if self.socks_config['user'] == '':
            self.socks_config['user'] = None
        if self.socks_config['pass'] == '':
            self.socks_config['pass'] = None
            
        # Check if PySocks is available when SOCKS5 is enabled
        if self.socks_config['enabled'] and not PYSOCKS_AVAILABLE:
            print("ERROR: SOCKS5 is enabled but PySocks is not installed. Install with: pip install pysocks")
            self.socks_config['enabled'] = False
        
    def _load_smtp_servers(self):
        """Load SMTP servers from config"""
        self.smtp_servers = []
        for section in self.config.sections():
            if section.startswith('SMTP.'):
                server = {
                    'name': section,
                    'host': self.config.get(section, 'host'),
                    'port': self.config.getint(section, 'port'),
                    'secure': self.config.getboolean(section, 'secure'),
                    'user': self.config.get(section, 'user'),
                    'password': self.config.get(section, 'pass'),
                    'from_email': self.config.get(section, 'fromEmail'),
                    'enabled': self.config.getboolean(section, 'enabled', fallback=True)
                }
                if server['enabled']:
                    self.smtp_servers.append(server)
        
        if not self.smtp_servers:
            print("Warning: No SMTP servers configured")
            
    def _load_recipients(self, recipients_file):
        """Load recipients from CSV file"""
        recipients = []
        try:
            with open(recipients_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if 'email' in row and row['email']:
                        recipients.append(row)
        except Exception as e:
            print(f"Error loading recipients: {e}")
        return recipients
    
    def _load_html_template(self, html_file):
        """Load HTML template"""
        with open(html_file, 'r', encoding='utf-8') as f:
            return f.read()
    
    def _personalize_message(self, template, recipient_data):
        """Personalize the message with recipient data"""
        message = template
        for key, value in recipient_data.items():
            placeholder = '{' + key + '}'
            message = message.replace(placeholder, str(value) if value else '')
        return message
    
    def _create_smtp_connection(self, smtp_server):
        """
        Create SMTP connection with optional SOCKS5 proxy routing.
        This is the core modification that adds proxy support.
        """
        if self.socks_config['enabled']:
            if not PYSOCKS_AVAILABLE:
                raise ImportError("PySocks is required for SOCKS5 proxy support. Install with: pip install pysocks")
            
            # Store original socket class
            original_socket = socket.socket
            
            # Set up SOCKS5 proxy globally for this connection
            socks.set_default_proxy(
                socks.SOCKS5,
                self.socks_config['host'],
                self.socks_config['port'],
                username=self.socks_config['user'],
                password=self.socks_config['pass']
            )
            
            # Monkey-patch socket to use SOCKS
            socket.socket = socks.socksocket
            
            try:
                # Create SMTP connection as normal (now routed through SOCKS5)
                if smtp_server['port'] == 465:
                    server = smtplib.SMTP_SSL(smtp_server['host'], smtp_server['port'])
                else:
                    server = smtplib.SMTP(smtp_server['host'], smtp_server['port'])
                    if smtp_server['secure']:
                        server.starttls()
                return server
            finally:
                # CRITICAL: Restore original socket class to avoid affecting other connections
                socket.socket = original_socket
        else:
            # Direct connection (original behavior)
            if smtp_server['port'] == 465:
                server = smtplib.SMTP_SSL(smtp_server['host'], smtp_server['port'])
            else:
                server = smtplib.SMTP(smtp_server['host'], smtp_server['port'])
                if smtp_server['secure']:
                    server.starttls()
            return server
    
    def _send_single_email(self, smtp_server, to_email, subject, html_content, from_name=None):
        """Send a single email using the specified SMTP server (with SOCKS5 support)"""
        try:
            # Create message
            msg = MIMEMultipart('alternative')
            from_display = from_name if from_name else smtp_server['user']
            msg['From'] = f"{from_display} <{smtp_server['from_email']}>"
            msg['To'] = to_email
            msg['Subject'] = subject
            
            # Attach HTML content
            msg.attach(MIMEText(html_content, 'html'))
            
            # Connect via SOCKS5 proxy if enabled, or direct if disabled
            server = self._create_smtp_connection(smtp_server)
            
            if smtp_server['user']:
                server.login(smtp_server['user'], smtp_server['password'])
            server.send_message(msg)
            server.quit()
            
            return True, "Success"
            
        except Exception as e:
            return False, str(e)
    
    def send_bulk_emails(self, recipients_file, html_file, dry_run=False,
                          skip_sent=True, campaign_id=None, tracking_base_url=""):
        """Send bulk emails to all recipients"""

        # Load data
        recipients = self._load_recipients(recipients_file)
        html_template = self._load_html_template(html_file)
        
        # Get configuration
        sending_speed = self.config.getint('BASICS', 'SendingSpeed', fallback=50)
        delay_seconds = self.config.getint('BASICS', 'DelayInSeconds', fallback=1)
        smtp_rotation = self.config.getboolean('BASICS', 'smtpRotation', fallback=True)
        emails_per_smtp = self.config.getint('BASICS', 'emailsPerSmtp', fallback=50)
        from_name = self.config.get('BASICS', 'FromName', fallback=None)
        subject_template = self.config.get('BASICS', 'Subject', fallback='Your Subject')
        
        # Track sent emails if skip_sent is True
        sent_emails = set()
        sent_log_file = 'sent_emails.log'
        if skip_sent and os.path.exists(sent_log_file):
            with open(sent_log_file, 'r') as f:
                sent_emails = set(line.strip() for line in f)
        
        # Statistics
        summary = {
            'total': len(recipients),
            'success': 0,
            'failed': 0,
            'skipped': 0,
            'rate_limited': 0
        }
        
        # Send emails
        smtp_index = 0
        emails_sent_this_server = 0
        
        for i, recipient in enumerate(recipients):
            # Check if stop requested
            if mailer_status.get('stop_requested', False):
                print("Stop requested, ending campaign")
                break
            
            email = recipient.get('email', '').strip()
            if not email:
                summary['skipped'] += 1
                continue
            
            # Check if already sent
            if skip_sent and email in sent_emails:
                print(f"Skipping {email} - already sent")
                summary['skipped'] += 1
                continue
            
            # Rotate SMTP server if needed
            if smtp_rotation and emails_sent_this_server >= emails_per_smtp:
                smtp_index = (smtp_index + 1) % len(self.smtp_servers)
                emails_sent_this_server = 0
            
            # Get current SMTP server
            current_smtp = self.smtp_servers[smtp_index % len(self.smtp_servers)] if self.smtp_servers else None
            
            if not current_smtp:
                print("No SMTP servers available")
                summary['failed'] += 1
                continue
            
            # Personalize subject
            subject = subject_template
            for key, value in recipient.items():
                placeholder = '{' + key + '}'
                subject = subject.replace(placeholder, str(value) if value else '')
            
            # Personalize content
            personalized_html = self._personalize_message(html_template, recipient)

            # Inject per-recipient tracking pixel + click rewriting
            if campaign_id and tracking_base_url and not dry_run:
                token = _tracker.generate_token(campaign_id, email)
                _tracker.register_token(token, campaign_id, email)
                personalized_html = _tracker.inject_tracking(
                    personalized_html, token, tracking_base_url
                )

            # Update status
            mailer_status['current_recipient'] = email
            mailer_status['progress'] = i + 1

            if dry_run:
                print(f"[DRY RUN] Would send to {email}")
                summary['success'] += 1
                log_msg = f"[DRY RUN] Would send to {email}"
            else:
                # Send email (now with SOCKS5 proxy support if configured)
                proxy_info = " (via SOCKS5)" if self.socks_config['enabled'] else ""
                success, error_msg = self._send_single_email(
                    current_smtp, email, subject, personalized_html, from_name
                )
                
                if success:
                    summary['success'] += 1
                    log_msg = f"Sent to {email} via {current_smtp['host']}{proxy_info}"
                    
                    # Log sent email
                    with open(sent_log_file, 'a') as f:
                        f.write(f"{email}\n")
                    sent_emails.add(email)
                    emails_sent_this_server += 1
                else:
                    summary['failed'] += 1
                    log_msg = f"Failed to send to {email}: {error_msg}"
                    print(log_msg)
            
            # Add log
            mailer_status['logs'].append({
                'timestamp': datetime.now(),
                'message': log_msg
            })
            
            # Keep only last 100 logs
            if len(mailer_status['logs']) > 100:
                mailer_status['logs'] = mailer_status['logs'][-100:]
            
            # Update global counters
            mailer_status['success'] = summary['success']
            mailer_status['failed'] = summary['failed']
            mailer_status['skipped'] = summary['skipped']
            
            # Delay between emails
            if not dry_run and i < len(recipients) - 1:
                time.sleep(delay_seconds)
        
        return summary

# Routes
@app.route('/')
def index():
    return render_template_string("""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Uhuru Mailer 2026 - Dashboard</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        :root {
            --primary: #6366f1;
            --secondary: #8b5cf6;
            --success: #10b981;
            --danger: #ef4444;
            --warning: #f59e0b;
            --info: #3b82f6;
            --dark: #1e293b;
            --darker: #0f172a;
            --light: #f1f5f9;
            --sidebar-bg: #1e293b;
            --card-bg: #334155;
            --text-primary: #f1f5f9;
            --text-secondary: #94a3b8;
            --border-color: #475569;
        }
        
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Inter', sans-serif;
            background-color: var(--darker);
            color: var(--text-primary);
            min-height: 100vh;
        }
        
        .container-fluid {
            padding: 2rem;
        }
        
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 1rem;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
            margin-bottom: 1.5rem;
        }
        
        .card-header {
            background: rgba(255, 255, 255, 0.05);
            border-bottom: 1px solid var(--border-color);
            padding: 1rem 1.5rem;
            border-radius: 1rem 1rem 0 0;
        }
        
        .card-body {
            padding: 1.5rem;
        }
        
        .stats-card {
            text-align: center;
            padding: 1.5rem;
        }
        
        .stats-icon {
            width: 60px;
            height: 60px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            margin: 0 auto 1rem;
            font-size: 1.5rem;
        }
        
        .stats-icon.primary {
            background: rgba(99, 102, 241, 0.2);
            color: var(--primary);
        }
        
        .stats-icon.success {
            background: rgba(16, 185, 129, 0.2);
            color: var(--success);
        }
        
        .stats-icon.danger {
            background: rgba(239, 68, 68, 0.2);
            color: var(--danger);
        }
        
        .stats-icon.warning {
            background: rgba(245, 158, 11, 0.2);
            color: var(--warning);
        }
        
        .stats-value {
            font-size: 2rem;
            font-weight: 700;
            margin-bottom: 0.5rem;
        }
        
        .stats-label {
            color: var(--text-secondary);
            font-size: 0.875rem;
            font-weight: 500;
        }
        
        .progress {
            height: 10px;
            background: rgba(255, 255, 255, 0.1);
            border-radius: 10px;
            overflow: hidden;
        }
        
        .progress-bar {
            background: var(--primary);
            height: 100%;
            transition: width 0.3s ease;
        }
        
        .log-container {
            background: rgba(0, 0, 0, 0.2);
            border: 1px solid var(--border-color);
            border-radius: 0.5rem;
            padding: 1rem;
            height: 300px;
            overflow-y: auto;
            font-family: 'Courier New', monospace;
            font-size: 0.875rem;
        }
        
        .log-entry {
            margin-bottom: 0.5rem;
            display: flex;
        }
        
        .log-timestamp {
            color: var(--text-secondary);
            margin-right: 1rem;
            min-width: 80px;
        }
        
        .log-message {
            color: var(--text-primary);
        }
        
        .form-control, .form-select {
            background: rgba(255, 255, 255, 0.1);
            border: 1px solid var(--border-color);
            color: var(--text-primary);
            border-radius: 0.5rem;
        }
        
        .form-control:focus, .form-select:focus {
            background: rgba(255, 255, 255, 0.15);
            border-color: var(--primary);
            box-shadow: 0 0 0 0.25rem rgba(99, 102, 241, 0.25);
            color: var(--text-primary);
        }
        
        .btn {
            border-radius: 0.5rem;
            font-weight: 500;
            padding: 0.5rem 1rem;
            transition: all 0.2s ease;
        }
        
        .btn-primary {
            background: var(--primary);
            border: none;
        }
        
        .btn-primary:hover {
            background: #5558e3;
            transform: translateY(-2px);
        }
        
        .btn-success {
            background: var(--success);
            border: none;
        }
        
        .btn-danger {
            background: var(--danger);
            border: none;
        }
        
        .btn-outline-primary {
            border: 1px solid var(--primary);
            color: var(--primary);
        }
        
        .btn-outline-primary:hover {
            background: var(--primary);
            color: white;
        }
        
        .status-badge {
            display: inline-flex;
            align-items: center;
            padding: 0.5rem 1rem;
            border-radius: 2rem;
            font-weight: 500;
            font-size: 0.875rem;
        }
        
        .status-badge.running {
            background: rgba(16, 185, 129, 0.2);
            color: var(--success);
        }
        
        .status-badge.ready {
            background: rgba(59, 130, 242, 0.2);
            color: var(--info);
        }
        
        .status-badge i {
            margin-right: 0.5rem;
        }
        
        .status-badge.running i {
            animation: pulse 1s infinite;
        }
        
        @keyframes pulse {
            0% { opacity: 1; }
            50% { opacity: 0.5; }
            100% { opacity: 1; }
        }
        
        .nav-link {
            color: var(--text-secondary);
            padding: 0.75rem 1rem;
            margin-bottom: 0.5rem;
            border-radius: 0.5rem;
            display: flex;
            align-items: center;
            transition: all 0.2s ease;
        }
        
        .nav-link:hover {
            background: rgba(99, 102, 241, 0.1);
            color: var(--text-primary);
        }
        
        .nav-link.active {
            background: var(--primary);
            color: white;
        }
        
        .nav-link i {
            width: 20px;
            margin-right: 0.75rem;
            text-align: center;
        }
        
        .sidebar {
            background: var(--sidebar-bg);
            padding: 1.5rem;
            border-radius: 1rem;
            margin-bottom: 2rem;
        }
        
        .topbar {
            background: var(--card-bg);
            border-radius: 1rem;
            padding: 1rem 1.5rem;
            margin-bottom: 2rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
        }
        
        .alert {
            border-radius: 0.5rem;
            border: none;
        }
        
        .table {
            color: var(--text-primary);
        }
        
        .table th {
            border-bottom: 1px solid var(--border-color);
            color: var(--text-secondary);
            font-weight: 500;
        }
        
        .table td {
            border-bottom: 1px solid rgba(255, 255, 255, 0.05);
        }
        
        .spinner {
            display: inline-block;
            width: 1rem;
            height: 1rem;
            border: 2px solid rgba(255, 255, 255, 0.3);
            border-radius: 50%;
            border-top-color: white;
            animation: spin 1s ease-in-out infinite;
        }
        
        @keyframes spin {
            to { transform: rotate(360deg); }
        }
        
        .proxy-indicator {
            background: rgba(139, 92, 246, 0.2);
            color: #a78bfa;
            padding: 0.25rem 0.75rem;
            border-radius: 1rem;
            font-size: 0.75rem;
            font-weight: 600;
            margin-left: 1rem;
        }

        /* Notification bell */
        .notif-bell { position:relative; cursor:pointer; margin-right:1rem; }
        .notif-bell i { font-size:1.2rem; color:var(--text-secondary); }
        .notif-badge {
            position:absolute; top:-5px; right:-5px;
            background:var(--danger); color:#fff;
            border-radius:50%; width:18px; height:18px;
            font-size:.65rem; display:flex; align-items:center;
            justify-content:center; display:none;
        }
        .notif-dropdown {
            position:absolute; top:2.5rem; right:0;
            background:var(--dark); border:1px solid var(--border-color);
            border-radius:.75rem; width:320px; max-height:360px;
            overflow-y:auto; z-index:9999; display:none;
            box-shadow:0 8px 24px rgba(0,0,0,.4);
        }
        .notif-item {
            padding:.75rem 1rem; border-bottom:1px solid rgba(255,255,255,.05);
            font-size:.8rem;
        }
        .notif-item:last-child { border-bottom:none; }
        .notif-item .badge-open  { background:rgba(16,185,129,.2); color:#10b981; padding:.2rem .5rem; border-radius:.5rem; font-size:.7rem; }
        .notif-item .badge-click { background:rgba(99,102,241,.2);  color:#818cf8; padding:.2rem .5rem; border-radius:.5rem; font-size:.7rem; }

        /* Toast */
        #toast-container { position:fixed; bottom:1.5rem; right:1.5rem; z-index:10000; }
        .toast-notif {
            background:var(--dark); border:1px solid var(--border-color);
            border-radius:.75rem; padding:.75rem 1.25rem;
            margin-top:.5rem; min-width:280px;
            box-shadow:0 4px 16px rgba(0,0,0,.5);
            animation:slideIn .3s ease;
            display:flex; align-items:center; gap:.75rem;
        }
        @keyframes slideIn { from{transform:translateX(120%);opacity:0} to{transform:translateX(0);opacity:1} }
        .toast-notif .t-icon { font-size:1.1rem; }
        .toast-notif .t-body { flex:1; font-size:.82rem; }
        .toast-notif .t-close { cursor:pointer; color:var(--text-secondary); }

        /* Tracking stat mini-cards */
        .track-stat { text-align:center; padding:1rem; }
        .track-stat .val { font-size:1.75rem; font-weight:700; }
        .track-stat .lbl { font-size:.75rem; color:var(--text-secondary); }
    </style>
</head>
<body>
    <div class="container-fluid">
        <div class="row">
            <div class="col-md-3">
                <div class="sidebar">
                    <div class="sidebar-header mb-4">
                        <div class="logo d-flex align-items-center">
                            <i class="fas fa-paper-plane me-2"></i>
                            <h4 class="mb-0">Uhuru Mailer</h4>
                        </div>
                    </div>
                    <ul class="nav flex-column">
                        <li class="nav-item">
                            <a class="nav-link active" href="/">
                                <i class="fas fa-tachometer-alt"></i>
                                <span>Dashboard</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/config">
                                <i class="fas fa-cog"></i>
                                <span>Configuration</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/letter">
                                <i class="fas fa-envelope"></i>
                                <span>Letter</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/recipients">
                                <i class="fas fa-users"></i>
                                <span>Recipients</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/analytics">
                                <i class="fas fa-chart-line"></i>
                                <span>Analytics</span>
                            </a>
                        </li>
                    </ul>
                </div>
            </div>
            <div class="col-md-9">
                <div class="topbar">
                    <div>
                        <h1 class="h3 mb-0">Dashboard</h1>
                        <p class="text-secondary mb-0">Email Campaign Management</p>
                    </div>
                    <div class="d-flex align-items-center">
                        <!-- Notification Bell -->
                        <div class="notif-bell me-2" id="notifBell" onclick="toggleNotifPanel()">
                            <i class="fas fa-bell"></i>
                            <span class="notif-badge" id="notifBadge">0</span>
                            <div class="notif-dropdown" id="notifPanel">
                                <div style="padding:.75rem 1rem;border-bottom:1px solid var(--border-color);font-size:.8rem;font-weight:600;color:var(--text-secondary)">
                                    LIVE EVENTS
                                </div>
                                <div id="notifList"><div style="padding:1rem;text-align:center;color:var(--text-secondary);font-size:.8rem">No events yet</div></div>
                            </div>
                        </div>
                        <div class="status-badge {% if mailer_status.running %}running{% else %}ready{% endif %}">
                            <i class="fas fa-circle"></i>
                            {% if mailer_status.running %}Running{% else %}Ready{% endif %}
                        </div>
                    </div>
                </div>
                
                {% with messages = get_flashed_messages(with_categories=true) %}
                    {% if messages %}
                        {% for category, message in messages %}
                            <div class="alert alert-{{ 'danger' if category == 'error' else category }} alert-dismissible fade show" role="alert">
                                {{ message }}
                                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
                            </div>
                        {% endfor %}
                    {% endif %}
                {% endwith %}
                
                <div class="row">
                    <div class="col-12">
                        <div class="card">
                            <div class="card-header d-flex justify-content-between align-items-center">
                                <h5 class="mb-0">Campaign Overview</h5>
                                <div>
                                    <button class="btn btn-sm btn-outline-primary me-2" onclick="location.reload()">
                                        <i class="fas fa-sync-alt"></i> Refresh
                                    </button>
                                </div>
                            </div>
                            <div class="card-body">
                                <div class="row mb-4">
                                    <div class="col-lg-3 col-md-6 mb-3">
                                        <div class="stats-card">
                                            <div class="stats-icon primary">
                                                <i class="fas fa-users"></i>
                                            </div>
                                            <div class="stats-value">{{ mailer_status.total }}</div>
                                            <div class="stats-label">Total Recipients</div>
                                        </div>
                                    </div>
                                    <div class="col-lg-3 col-md-6 mb-3">
                                        <div class="stats-card">
                                            <div class="stats-icon success">
                                                <i class="fas fa-check-circle"></i>
                                            </div>
                                            <div class="stats-value">{{ mailer_status.success }}</div>
                                            <div class="stats-label">Success</div>
                                        </div>
                                    </div>
                                    <div class="col-lg-3 col-md-6 mb-3">
                                        <div class="stats-card">
                                            <div class="stats-icon danger">
                                                <i class="fas fa-times-circle"></i>
                                            </div>
                                            <div class="stats-value">{{ mailer_status.failed }}</div>
                                            <div class="stats-label">Failed</div>
                                        </div>
                                    </div>
                                    <div class="col-lg-3 col-md-6 mb-3">
                                        <div class="stats-card">
                                            <div class="stats-icon warning">
                                                <i class="fas fa-exclamation-triangle"></i>
                                            </div>
                                            <div class="stats-value">{{ mailer_status.skipped }}</div>
                                            <div class="stats-label">Skipped</div>
                                        </div>
                                    </div>
                                </div>

                                <!-- Tracking live stats -->
                                <div class="row mb-3" id="tracking-row">
                                    <div class="col-12 mb-2">
                                        <span style="font-size:.75rem;color:var(--text-secondary);font-weight:600;letter-spacing:.05em">LIVE TRACKING</span>
                                        <a href="/analytics" style="font-size:.75rem;margin-left:.75rem;color:var(--primary)">View full analytics →</a>
                                    </div>
                                    <div class="col-4">
                                        <div class="card" style="padding:0">
                                            <div class="track-stat">
                                                <div class="val" id="t-opens" style="color:#10b981">0</div>
                                                <div class="lbl">Unique Opens</div>
                                            </div>
                                        </div>
                                    </div>
                                    <div class="col-4">
                                        <div class="card" style="padding:0">
                                            <div class="track-stat">
                                                <div class="val" id="t-clicks" style="color:#6366f1">0</div>
                                                <div class="lbl">Unique Clicks</div>
                                            </div>
                                        </div>
                                    </div>
                                    <div class="col-4">
                                        <div class="card" style="padding:0">
                                            <div class="track-stat">
                                                <div class="val" id="t-rate" style="color:#f59e0b">—</div>
                                                <div class="lbl">Open Rate</div>
                                            </div>
                                        </div>
                                    </div>
                                </div>
                                
                                {% if mailer_status.total > 0 %}
                                <div class="mb-4">
                                    <div class="d-flex justify-content-between mb-2">
                                        <span>Progress</span>
                                        <span>{{ "%.1f"|format(mailer_status.progress / mailer_status.total * 100 if mailer_status.total > 0 else 0) }}%</span>
                                    </div>
                                    <div class="progress">
                                        <div class="progress-bar" style="width: {{ mailer_status.progress / mailer_status.total * 100 if mailer_status.total > 0 else 0 }}%"></div>
                                    </div>
                                </div>
                                {% endif %}
                                
                                <div class="row">
                                    <div class="col-md-8 mb-4">
                                        <div class="card">
                                            <div class="card-header d-flex justify-content-between align-items-center">
                                                <h5 class="mb-0">Recent Logs</h5>
                                            </div>
                                            <div class="card-body">
                                                <div class="log-container">
                                                    {% if mailer_status.logs %}
                                                        {% for log in mailer_status.logs[-20:] %}
                                                            <div class="log-entry">
                                                                <span class="log-timestamp">{{ log.timestamp.strftime('%H:%M:%S') if log.timestamp else '' }}</span>
                                                                <span class="log-message">{{ log.message }}</span>
                                                            </div>
                                                        {% endfor %}
                                                    {% else %}
                                                        <div class="log-entry">
                                                            <span class="log-timestamp">--:--:--</span>
                                                            <span class="log-message">No logs yet. Start a campaign to see activity.</span>
                                                        </div>
                                                    {% endif %}
                                                </div>
                                            </div>
                                        </div>
                                    </div>
                                    <div class="col-md-4 mb-4">
                                        <div class="card">
                                            <div class="card-header">
                                                <h5 class="mb-0">Send New Campaign</h5>
                                            </div>
                                            <div class="card-body">
                                                <form method="post" action="/send">
                                                    <div class="row mb-3">
                                                        <div class="col-12">
                                                            <label for="campaign_name" class="form-label">Campaign Name</label>
                                                            <input type="text" class="form-control" id="campaign_name" name="campaign_name" placeholder="My Campaign" required>
                                                        </div>
                                                    </div>
                                                    
                                                    <div class="row mb-3">
                                                        <div class="col-6">
                                                            <div class="form-check form-switch">
                                                                <input class="form-check-input" type="checkbox" name="dry_run" id="dry_run">
                                                                <label class="form-check-label" for="dry_run">
                                                                    Dry Run (don't send)
                                                                </label>
                                                            </div>
                                                        </div>
                                                        <div class="col-6">
                                                            <div class="form-check form-switch">
                                                                <input class="form-check-input" type="checkbox" name="skip_sent" id="skip_sent" checked>
                                                                <label class="form-check-label" for="skip_sent">
                                                                    Skip already sent
                                                                </label>
                                                            </div>
                                                        </div>
                                                    </div>
                                                    
                                                    <div class="d-grid gap-2">
                                                        <button type="submit" class="btn btn-primary btn-lg" {% if mailer_status.running %}disabled{% endif %}>
                                                            <i class="fas fa-paper-plane me-2"></i> Send Campaign
                                                        </button>
                                                        {% if mailer_status.running %}
                                                        <a href="/stop" class="btn btn-danger">
                                                            <i class="fas fa-stop me-2"></i> Stop Campaign
                                                        </a>
                                                        {% endif %}
                                                    </div>
                                                </form>
                                            </div>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    
    <!-- Toast container -->
    <div id="toast-container"></div>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        // ── Auto-refresh while running ────────────────────────────────────
        function updateStatus() {
            fetch('/status').then(r => r.json()).then(data => {
                if (data.running) setTimeout(() => location.reload(), 2000);
            });
        }
        {% if mailer_status.running %}
        setTimeout(updateStatus, 2000);
        {% endif %}

        // ── Notification bell ─────────────────────────────────────────────
        let unreadCount = 0;
        const badge    = document.getElementById('notifBadge');
        const notifList= document.getElementById('notifList');

        function toggleNotifPanel() {
            const panel = document.getElementById('notifPanel');
            panel.style.display = panel.style.display === 'block' ? 'none' : 'block';
            if (panel.style.display === 'block') {
                unreadCount = 0;
                badge.style.display = 'none';
            }
        }
        document.addEventListener('click', e => {
            const bell = document.getElementById('notifBell');
            if (!bell.contains(e.target)) document.getElementById('notifPanel').style.display = 'none';
        });

        function addNotifItem(d) {
            const first = notifList.querySelector('.no-events');
            if (first) first.remove();
            const item = document.createElement('div');
            item.className = 'notif-item';
            const icon   = d.type === 'open' ? '📬' : '🖱️';
            const badgeCls = d.type === 'open' ? 'badge-open' : 'badge-click';
            item.innerHTML = `<span class="${badgeCls}">${d.type}</span>
              <span style="margin-left:.5rem">${icon} <strong>${d.email}</strong></span>
              <div style="color:var(--text-secondary);font-size:.72rem;margin-top:.2rem">${d.time} · ${d.campaign}</div>`;
            notifList.prepend(item);
            if (notifList.children.length > 50) notifList.lastChild.remove();
        }

        // ── Toast notification ────────────────────────────────────────────
        function showToast(d) {
            const container = document.getElementById('toast-container');
            const toast = document.createElement('div');
            toast.className = 'toast-notif';
            const icon  = d.type === 'open' ? '📬' : '🖱️';
            const label = d.type === 'open' ? 'Opened your email' : 'Clicked a link';
            toast.innerHTML = `<span class="t-icon">${icon}</span>
              <div class="t-body"><strong>${d.email}</strong><br/><span style="color:var(--text-secondary)">${label}</span></div>
              <span class="t-close" onclick="this.parentElement.remove()">✕</span>`;
            container.appendChild(toast);
            setTimeout(() => toast.remove(), 6000);
        }

        // ── SSE connection ────────────────────────────────────────────────
        let opens = 0, clicks = 0;
        const tOpens  = document.getElementById('t-opens');
        const tClicks = document.getElementById('t-clicks');
        const tRate   = document.getElementById('t-rate');

        function updateTrackingStats() {
            fetch('/api/tracking').then(r=>r.json()).then(d => {
                opens  = d.total_unique_opens  || 0;
                clicks = d.total_unique_clicks || 0;
                tOpens.textContent  = opens;
                tClicks.textContent = clicks;
                const sent = {{ mailer_status.success }};
                tRate.textContent = sent > 0 ? (opens/sent*100).toFixed(0)+'%' : '—';
            }).catch(()=>{});
        }
        updateTrackingStats();

        const es = new EventSource('/track/stream');
        es.onmessage = function(e) {
            const d = JSON.parse(e.data);
            if (d.ping) return;

            // Update counters
            if (d.type === 'open')  { opens++;  tOpens.textContent  = opens;  }
            if (d.type === 'click') { clicks++; tClicks.textContent = clicks; }
            const sent = {{ mailer_status.success }};
            if (sent > 0) tRate.textContent = (opens/sent*100).toFixed(0) + '%';

            // Notification bell
            unreadCount++;
            badge.textContent = unreadCount > 9 ? '9+' : unreadCount;
            badge.style.display = 'flex';
            addNotifItem(d);

            // Toast
            showToast(d);
        };
        es.onerror = function() { setTimeout(()=>{}, 3000); };
    </script>
</body>
</html>
""", mailer_status=mailer_status)

@app.route('/config')
def config():
    config_path = 'config.ini'
    config_exists = os.path.exists(config_path)
    
    if config_exists:
        with open(config_path, 'r') as f:
            config_content = f.read()
    else:
        config_content = """[BASICS]
smtpRotation = true
emailsPerSmtp = 50
SendingSpeed = 50
DelayInSeconds = 1
RandomSubject = false
FromName = Your Name
Subject = Your Subject Template

[SMTP.1]
enabled = true
host = smtp.gmail.com
port = 587
secure = true
user = your_email@gmail.com
pass = your_app_password
fromEmail = your_email@gmail.com
allowPooling = true

[SOCKS5]
enabled = false
host = 127.0.0.1
port = 1080
user = 
pass = """
    
    return render_template_string("""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Uhuru Mailer 2026 - Configuration</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        :root {
            --primary: #6366f1;
            --secondary: #8b5cf6;
            --success: #10b981;
            --danger: #ef4444;
            --warning: #f59e0b;
            --info: #3b82f6;
            --dark: #1e293b;
            --darker: #0f172a;
            --light: #f1f5f9;
            --sidebar-bg: #1e293b;
            --card-bg: #334155;
            --text-primary: #f1f5f9;
            --text-secondary: #94a3b8;
            --border-color: #475569;
        }
        
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Inter', sans-serif;
            background-color: var(--darker);
            color: var(--text-primary);
            min-height: 100vh;
        }
        
        .container-fluid {
            padding: 2rem;
        }
        
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 1rem;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
            margin-bottom: 1.5rem;
        }
        
        .card-header {
            background: rgba(255, 255, 255, 0.05);
            border-bottom: 1px solid var(--border-color);
            padding: 1rem 1.5rem;
            border-radius: 1rem 1rem 0 0;
        }
        
        .card-body {
            padding: 1.5rem;
        }
        
        .form-control, .form-select {
            background: rgba(255, 255, 255, 0.1);
            border: 1px solid var(--border-color);
            color: var(--text-primary);
            border-radius: 0.5rem;
        }
        
        .form-control:focus, .form-select:focus {
            background: rgba(255, 255, 255, 0.15);
            border-color: var(--primary);
            box-shadow: 0 0 0 0.25rem rgba(99, 102, 241, 0.25);
            color: var(--text-primary);
        }
        
        .btn {
            border-radius: 0.5rem;
            font-weight: 500;
            padding: 0.5rem 1rem;
            transition: all 0.2s ease;
        }
        
        .btn-primary {
            background: var(--primary);
            border: none;
        }
        
        .btn-primary:hover {
            background: #5558e3;
            transform: translateY(-2px);
        }
        
        .status-badge {
            display: inline-flex;
            align-items: center;
            padding: 0.5rem 1rem;
            border-radius: 2rem;
            font-weight: 500;
            font-size: 0.875rem;
        }
        
        .status-badge.running {
            background: rgba(16, 185, 129, 0.2);
            color: var(--success);
        }
        
        .status-badge.ready {
            background: rgba(59, 130, 246, 0.2);
            color: var(--info);
        }
        
        .status-badge i {
            margin-right: 0.5rem;
        }
        
        .nav-link {
            color: var(--text-secondary);
            padding: 0.75rem 1rem;
            margin-bottom: 0.5rem;
            border-radius: 0.5rem;
            display: flex;
            align-items: center;
            transition: all 0.2s ease;
        }
        
        .nav-link:hover {
            background: rgba(99, 102, 241, 0.1);
            color: var(--text-primary);
        }
        
        .nav-link.active {
            background: var(--primary);
            color: white;
        }
        
        .nav-link i {
            width: 20px;
            margin-right: 0.75rem;
            text-align: center;
        }
        
        .sidebar {
            background: var(--sidebar-bg);
            padding: 1.5rem;
            border-radius: 1rem;
            margin-bottom: 2rem;
        }
        
        .topbar {
            background: var(--card-bg);
            border-radius: 1rem;
            padding: 1rem 1.5rem;
            margin-bottom: 2rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
        }
        
        .alert {
            border-radius: 0.5rem;
            border: none;
        }
        
        .config-section {
            color: var(--text-secondary);
            margin-top: 1rem;
            margin-bottom: 0.5rem;
            font-weight: 600;
        }
    </style>
</head>
<body>
    <div class="container-fluid">
        <div class="row">
            <div class="col-md-3">
                <div class="sidebar">
                    <div class="sidebar-header mb-4">
                        <div class="logo d-flex align-items-center">
                            <i class="fas fa-paper-plane me-2"></i>
                            <h4 class="mb-0">Uhuru Mailer</h4>
                        </div>
                    </div>
                    <ul class="nav flex-column">
                        <li class="nav-item">
                            <a class="nav-link" href="/">
                                <i class="fas fa-tachometer-alt"></i>
                                <span>Dashboard</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link active" href="/config">
                                <i class="fas fa-cog"></i>
                                <span>Configuration</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/letter">
                                <i class="fas fa-envelope"></i>
                                <span>Letter</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/recipients">
                                <i class="fas fa-users"></i>
                                <span>Recipients</span>
                            </a>
                        </li>
                    </ul>
                </div>
            </div>
            <div class="col-md-9">
                <div class="topbar">
                    <div>
                        <h1 class="h3 mb-0">Configuration</h1>
                        <p class="text-secondary mb-0">SMTP & SOCKS5 Proxy Configuration</p>
                    </div>
                    <div class="d-flex align-items-center">
                        <div class="status-badge ready">
                            <i class="fas fa-circle"></i>
                            Ready
                        </div>
                    </div>
                </div>
                
                {% with messages = get_flashed_messages(with_categories=true) %}
                    {% if messages %}
                        {% for category, message in messages %}
                            <div class="alert alert-{{ 'danger' if category == 'error' else category }} alert-dismissible fade show" role="alert">
                                {{ message }}
                                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
                            </div>
                        {% endfor %}
                    {% endif %}
                {% endwith %}
                
                <div class="row">
                    <div class="col-12">
                        <div class="card">
                            <div class="card-header">
                                <h5 class="mb-0">SMTP & SOCKS5 Configuration</h5>
                            </div>
                            <div class="card-body">
                                <form method="post" action="/save_config">
                                    <div class="mb-3">
                                        <label for="config_content" class="form-label">Configuration Content (INI format)</label>
                                        <textarea class="form-control font-monospace" id="config_content" name="config_content" rows="25">{{ config_content }}</textarea>
                                    </div>
                                    <div class="d-flex justify-content-between">
                                        <small class="text-muted">
                                            <i class="fas fa-info-circle me-1"></i>
                                            Configure SMTP servers and SOCKS5 proxy here. Set SOCKS5 'enabled = true' to route all SMTP traffic through the proxy.
                                        </small>
                                        <button type="submit" class="btn btn-primary">
                                            <i class="fas fa-save me-1"></i> Save Configuration
                                        </button>
                                    </div>
                                </form>
                            </div>
                        </div>
                    </div>
                </div>
                
                <div class="row mt-4">
                    <div class="col-md-6">
                        <div class="card">
                            <div class="card-header">
                                <h5 class="mb-0">Test SMTP Connection</h5>
                            </div>
                            <div class="card-body">
                                <form method="post" action="/test_smtp">
                                    <div class="mb-3">
                                        <label for="test_email" class="form-label">Test Email Address</label>
                                        <input type="email" class="form-control" id="test_email" name="test_email" placeholder="test@example.com" required>
                                    </div>
                                    <button type="submit" class="btn btn-primary">
                                        <i class="fas fa-paper-plane me-1"></i> Test Connection
                                    </button>
                                </form>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
""", config_content=config_content)

@app.route('/save_config', methods=['POST'])
def save_config():
    config_content = request.form.get('config_content')
    
    with open('config.ini', 'w') as f:
        f.write(config_content)
    
    flash('Configuration saved successfully!', 'success')
    return redirect('/config')

@app.route('/test_smtp', methods=['POST'])
def test_smtp():
    test_email = request.form.get('test_email')
    
    try:
        # Load config
        config = configparser.ConfigParser()
        config.read('config.ini')
        
        # Get first SMTP server
        smtp_host = config.get('SMTP.1', 'host')
        smtp_port = config.getint('SMTP.1', 'port')
        smtp_user = config.get('SMTP.1', 'user')
        smtp_pass = config.get('SMTP.1', 'pass')
        smtp_secure = config.getboolean('SMTP.1', 'secure')
        from_email = config.get('SMTP.1', 'fromEmail')
        
        # Check SOCKS5 config
        socks_enabled = config.getboolean('SOCKS5', 'enabled', fallback=False)
        socks_host = config.get('SOCKS5', 'host', fallback='127.0.0.1')
        socks_port = config.getint('SOCKS5', 'port', fallback=1080)
        socks_user = config.get('SOCKS5', 'user', fallback=None)
        socks_pass = config.get('SOCKS5', 'pass', fallback=None)
        
        socks_user = socks_user if socks_user else None
        socks_pass = socks_pass if socks_pass else None
        
        proxy_info = ""
        
        # Create test message
        msg = MIMEMultipart()
        msg['From'] = from_email
        msg['To'] = test_email
        msg['Subject'] = 'Test Email from Uhuru Mailer'
        
        body = "This is a test email from Uhuru Mailer to verify your SMTP configuration."
        msg.attach(MIMEText(body, 'plain'))
        
        # Send email (with SOCKS5 support if enabled)
        if socks_enabled and PYSOCKS_AVAILABLE:
            # Set up SOCKS5 proxy
            original_socket = socket.socket
            socks.set_default_proxy(socks.SOCKS5, socks_host, socks_port, username=socks_user, password=socks_pass)
            socket.socket = socks.socksocket
            proxy_info = f" (via SOCKS5 proxy {socks_host}:{socks_port})"
        
        try:
            if smtp_port == 465:
                server = smtplib.SMTP_SSL(smtp_host, smtp_port)
            else:
                server = smtplib.SMTP(smtp_host, smtp_port)
                if smtp_secure:
                    server.starttls()
            
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
            server.quit()
            
            flash(f'Test email sent successfully!{proxy_info}', 'success')
        finally:
            if socks_enabled and PYSOCKS_AVAILABLE:
                # Restore original socket
                socket.socket = original_socket
                
    except Exception as e:
        flash(f'Error sending test email: {str(e)}', 'error')
    
    return redirect('/config')

@app.route('/letter')
def letter():
    letter_path = 'letter.html'
    letter_exists = os.path.exists(letter_path)
    
    if letter_exists:
        with open(letter_path, 'r') as f:
            letter_content = f.read()
    else:
        letter_content = """<!DOCTYPE html>
<html>
<head>
    <title>Email Template</title>
    <style>
        body { font-family: Arial, sans-serif; margin: 0; padding: 20px; }
        .container { max-width: 600px; margin: 0 auto; }
    </style>
</head>
<body>
    <div class="container">
        <h2>Special Offer Just for You!</h2>
        <p>Dear {first_name} {last_name},</p>
        <p>This is your email content. You can use placeholders like {company}, {department}, etc.</p>
        <p>Best regards,<br>Your Name</p>
    </div>
</body>
</html>"""
    
    return render_template_string("""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Uhuru Mailer 2026 - Letter</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        :root {
            --primary: #6366f1;
            --secondary: #8b5cf6;
            --success: #10b981;
            --danger: #ef4444;
            --warning: #f59e0b;
            --info: #3b82f6;
            --dark: #1e293b;
            --darker: #0f172a;
            --light: #f1f5f9;
            --sidebar-bg: #1e293b;
            --card-bg: #334155;
            --text-primary: #f1f5f9;
            --text-secondary: #94a3b8;
            --border-color: #475569;
        }
        
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Inter', sans-serif;
            background-color: var(--darker);
            color: var(--text-primary);
            min-height: 100vh;
        }
        
        .container-fluid {
            padding: 2rem;
        }
        
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 1rem;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
            margin-bottom: 1.5rem;
        }
        
        .card-header {
            background: rgba(255, 255, 255, 0.05);
            border-bottom: 1px solid var(--border-color);
            padding: 1rem 1.5rem;
            border-radius: 1rem 1rem 0 0;
        }
        
        .card-body {
            padding: 1.5rem;
        }
        
        .form-control, .form-select {
            background: rgba(255, 255, 255, 0.1);
            border: 1px solid var(--border-color);
            color: var(--text-primary);
            border-radius: 0.5rem;
        }
        
        .form-control:focus, .form-select:focus {
            background: rgba(255, 255, 255, 0.15);
            border-color: var(--primary);
            box-shadow: 0 0 0 0.25rem rgba(99, 102, 241, 0.25);
            color: var(--text-primary);
        }
        
        .btn {
            border-radius: 0.5rem;
            font-weight: 500;
            padding: 0.5rem 1rem;
            transition: all 0.2s ease;
        }
        
        .btn-primary {
            background: var(--primary);
            border: none;
        }
        
        .btn-primary:hover {
            background: #5558e3;
            transform: translateY(-2px);
        }
        
        .status-badge {
            display: inline-flex;
            align-items: center;
            padding: 0.5rem 1rem;
            border-radius: 2rem;
            font-weight: 500;
            font-size: 0.875rem;
        }
        
        .status-badge.running {
            background: rgba(16, 185, 129, 0.2);
            color: var(--success);
        }
        
        .status-badge.ready {
            background: rgba(59, 130, 246, 0.2);
            color: var(--info);
        }
        
        .status-badge i {
            margin-right: 0.5rem;
        }
        
        .nav-link {
            color: var(--text-secondary);
            padding: 0.75rem 1rem;
            margin-bottom: 0.5rem;
            border-radius: 0.5rem;
            display: flex;
            align-items: center;
            transition: all 0.2s ease;
        }
        
        .nav-link:hover {
            background: rgba(99, 102, 241, 0.1);
            color: var(--text-primary);
        }
        
        .nav-link.active {
            background: var(--primary);
            color: white;
        }
        
        .nav-link i {
            width: 20px;
            margin-right: 0.75rem;
            text-align: center;
        }
        
        .sidebar {
            background: var(--sidebar-bg);
            padding: 1.5rem;
            border-radius: 1rem;
            margin-bottom: 2rem;
        }
        
        .topbar {
            background: var(--card-bg);
            border-radius: 1rem;
            padding: 1rem 1.5rem;
            margin-bottom: 2rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
        }
        
        .alert {
            border-radius: 0.5rem;
            border: none;
        }
        
        .table {
            color: var(--text-primary);
        }
        
        .table th {
            border-bottom: 1px solid var(--border-color);
            color: var(--text-secondary);
            font-weight: 500;
        }
        
        .table td {
            border-bottom: 1px solid rgba(255, 255, 255, 0.05);
        }
    </style>
</head>
<body>
    <div class="container-fluid">
        <div class="row">
            <div class="col-md-3">
                <div class="sidebar">
                    <div class="sidebar-header mb-4">
                        <div class="logo d-flex align-items-center">
                            <i class="fas fa-paper-plane me-2"></i>
                            <h4 class="mb-0">Uhuru Mailer</h4>
                        </div>
                    </div>
                    <ul class="nav flex-column">
                        <li class="nav-item">
                            <a class="nav-link" href="/">
                                <i class="fas fa-tachometer-alt"></i>
                                <span>Dashboard</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/config">
                                <i class="fas fa-cog"></i>
                                <span>Configuration</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link active" href="/letter">
                                <i class="fas fa-envelope"></i>
                                <span>Letter</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/recipients">
                                <i class="fas fa-users"></i>
                                <span>Recipients</span>
                            </a>
                        </li>
                    </ul>
                </div>
            </div>
            <div class="col-md-9">
                <div class="topbar">
                    <div>
                        <h1 class="h3 mb-0">Letter</h1>
                        <p class="text-secondary mb-0">Email Letter Content</p>
                    </div>
                    <div class="d-flex align-items-center">
                        <div class="status-badge ready">
                            <i class="fas fa-circle"></i>
                            Ready
                        </div>
                    </div>
                </div>
                
                {% with messages = get_flashed_messages(with_categories=true) %}
                    {% if messages %}
                        {% for category, message in messages %}
                            <div class="alert alert-{{ 'danger' if category == 'error' else category }} alert-dismissible fade show" role="alert">
                                {{ message }}
                                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
                            </div>
                        {% endfor %}
                    {% endif %}
                {% endwith %}
                
                <div class="row">
                    <div class="col-12">
                        <div class="card">
                            <div class="card-header">
                                <h5 class="mb-0">Email Letter Content</h5>
                            </div>
                            <div class="card-body">
                                <form method="post" action="/save_letter">
                                    <div class="mb-3">
                                        <label for="letter_content" class="form-label">Letter Content (HTML format)</label>
                                        <textarea class="form-control font-monospace" id="letter_content" name="letter_content" rows="20">{{ letter_content }}</textarea>
                                    </div>
                                    <div class="d-flex justify-content-between">
                                        <div>
                                            <small class="text-muted">
                                                <i class="fas fa-info-circle me-1"></i>
                                                Use HTML format for rich content. You can use placeholders like {first_name}, {last_name}, {company}, etc. for personalization.
                                            </small>
                                        </div>
                                        <div>
                                            <button type="button" class="btn btn-outline-primary me-2" onclick="previewLetter()">
                                                <i class="fas fa-eye me-1"></i> Preview
                                            </button>
                                            <button type="button" class="btn btn-outline-primary me-2" onclick="document.getElementById('aiModal').style.display='flex'" style="background:linear-gradient(135deg,#6366f1,#8b5cf6);border:none;color:#fff">
                                                <i class="fas fa-magic me-1"></i> Generate with AI
                                            </button>
                                            <button type="submit" class="btn btn-primary">
                                                <i class="fas fa-save me-1"></i> Save Letter
                                            </button>
                                        </div>
                                    </div>
                                </form>
                            </div>
                        </div>
                    </div>
                </div>

                <!-- AI Generate Modal -->
                <div id="aiModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9999;align-items:center;justify-content:center">
                    <div style="background:#1e293b;border:1px solid #475569;border-radius:1rem;padding:2rem;width:480px;max-width:95vw">
                        <h5 class="mb-3"><i class="fas fa-magic me-2" style="color:#8b5cf6"></i>Generate Email with Claude AI</h5>
                        <div class="mb-3">
                            <label class="form-label">Email type</label>
                            <select id="ai-type" class="form-select">
                                <option value="newsletter">Newsletter</option>
                                <option value="promotional">Promotional / offer</option>
                                <option value="announcement">Announcement</option>
                                <option value="follow-up">Follow-up</option>
                                <option value="welcome">Welcome email</option>
                                <option value="event invitation">Event invitation</option>
                            </select>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">Brand / company name</label>
                            <input id="ai-brand" class="form-control" placeholder="Your Company Name"/>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">Primary brand colour</label>
                            <input id="ai-color" type="color" class="form-control form-control-color" value="#1a4d6b"/>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">Tone</label>
                            <select id="ai-tone" class="form-select">
                                <option value="professional">Professional</option>
                                <option value="friendly">Friendly</option>
                                <option value="bold and energetic">Bold &amp; energetic</option>
                                <option value="minimal and clean">Minimal &amp; clean</option>
                            </select>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">Topic / key message</label>
                            <textarea id="ai-topic" class="form-control" rows="2" placeholder="Describe the main message or purpose of this email…"></textarea>
                        </div>
                        <div id="ai-error" style="color:#ef4444;font-size:.82rem;margin-bottom:.75rem;display:none"></div>
                        <div class="d-flex justify-content-end gap-2">
                            <button class="btn btn-secondary" onclick="document.getElementById('aiModal').style.display='none'">Cancel</button>
                            <button class="btn btn-primary" id="ai-gen-btn" onclick="generateEmail()" style="background:linear-gradient(135deg,#6366f1,#8b5cf6);border:none">
                                <i class="fas fa-magic me-1"></i> Generate
                            </button>
                        </div>
                    </div>
                </div>

                <div class="row mt-4">
                    <div class="col-md-6">
                        <div class="card">
                            <div class="card-header">
                                <h5 class="mb-0">Available Placeholders</h5>
                            </div>
                            <div class="card-body">
                                <div class="table-responsive">
                                    <table class="table table-dark">
                                        <thead>
                                            <tr>
                                                <th>Placeholder</th>
                                                <th>Description</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            <tr>
                                                <td>{email}</td>
                                                <td>Recipient's email address</td>
                                            </tr>
                                            <tr>
                                                <td>{first_name}</td>
                                                <td>Recipient's first name</td>
                                            </tr>
                                            <tr>
                                                <td>{last_name}</td>
                                                <td>Recipient's last name</td>
                                            </tr>
                                            <tr>
                                                <td>{company}</td>
                                                <td>Recipient's company</td>
                                            </tr>
                                        </tbody>
                                    </table>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        function previewLetter() {
            const letterContent = document.getElementById('letter_content').value;
            const w = window.open('', '_blank');
            w.document.write(letterContent);
            w.document.close();
        }

        async function generateEmail() {
            const btn = document.getElementById('ai-gen-btn');
            const errBox = document.getElementById('ai-error');
            errBox.style.display = 'none';
            btn.disabled = true;
            btn.innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i> Generating…';
            try {
                const resp = await fetch('/ai/generate', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({
                        type:  document.getElementById('ai-type').value,
                        brand: document.getElementById('ai-brand').value || 'Your Company',
                        color: document.getElementById('ai-color').value,
                        tone:  document.getElementById('ai-tone').value,
                        topic: document.getElementById('ai-topic').value,
                    })
                });
                const data = await resp.json();
                if (data.ok) {
                    document.getElementById('letter_content').value = data.html;
                    document.getElementById('aiModal').style.display = 'none';
                } else {
                    errBox.textContent = data.error;
                    errBox.style.display = 'block';
                }
            } catch(e) {
                errBox.textContent = 'Network error: ' + e.message;
                errBox.style.display = 'block';
            } finally {
                btn.disabled = false;
                btn.innerHTML = '<i class="fas fa-magic me-1"></i> Generate';
            }
        }
    </script>
</body>
</html>
""", letter_content=letter_content)

@app.route('/save_letter', methods=['POST'])
def save_letter():
    letter_content = request.form.get('letter_content')
    
    with open('letter.html', 'w', encoding='utf-8') as f:
        f.write(letter_content)
    
    flash('Letter saved successfully!', 'success')
    return redirect('/letter')

@app.route('/recipients')
def recipients():
    recipients_path = 'recipients.csv'
    recipients_exists = os.path.exists(recipients_path)
    
    if recipients_exists:
        with open(recipients_path, 'r') as f:
            recipients_content = f.read()
    else:
        recipients_content = """email,first_name,last_name,company,department
john.doe@example.com,John,Doe,Acme Corp,Finance
jane.smith@example.com,Jane,Smith,Tech Solutions,Marketing
bob.johnson@example.com,Bob,Johnson,Global Industries,HR"""
    
    return render_template_string("""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Uhuru Mailer 2026 - Recipients</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        :root {
            --primary: #6366f1;
            --secondary: #8b5cf6;
            --success: #10b981;
            --danger: #ef4444;
            --warning: #f59e0b;
            --info: #3b82f6;
            --dark: #1e293b;
            --darker: #0f172a;
            --light: #f1f5f9;
            --sidebar-bg: #1e293b;
            --card-bg: #334155;
            --text-primary: #f1f5f9;
            --text-secondary: #94a3b8;
            --border-color: #475569;
        }
        
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: 'Inter', sans-serif;
            background-color: var(--darker);
            color: var(--text-primary);
            min-height: 100vh;
        }
        
        .container-fluid {
            padding: 2rem;
        }
        
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 1rem;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
            margin-bottom: 1.5rem;
        }
        
        .card-header {
            background: rgba(255, 255, 255, 0.05);
            border-bottom: 1px solid var(--border-color);
            padding: 1rem 1.5rem;
            border-radius: 1rem 1rem 0 0;
        }
        
        .card-body {
            padding: 1.5rem;
        }
        
        .form-control, .form-select {
            background: rgba(255, 255, 255, 0.1);
            border: 1px solid var(--border-color);
            color: var(--text-primary);
            border-radius: 0.5rem;
        }
        
        .form-control:focus, .form-select:focus {
            background: rgba(255, 255, 255, 0.15);
            border-color: var(--primary);
            box-shadow: 0 0 0 0.25rem rgba(99, 102, 241, 0.25);
            color: var(--text-primary);
        }
        
        .btn {
            border-radius: 0.5rem;
            font-weight: 500;
            padding: 0.5rem 1rem;
            transition: all 0.2s ease;
        }
        
        .btn-primary {
            background: var(--primary);
            border: none;
        }
        
        .btn-primary:hover {
            background: #5558e3;
            transform: translateY(-2px);
        }
        
        .status-badge {
            display: inline-flex;
            align-items: center;
            padding: 0.5rem 1rem;
            border-radius: 2rem;
            font-weight: 500;
            font-size: 0.875rem;
        }
        
        .status-badge.running {
            background: rgba(16, 185, 129, 0.2);
            color: var(--success);
        }
        
        .status-badge.ready {
            background: rgba(59, 130, 246, 0.2);
            color: var(--info);
        }
        
        .status-badge i {
            margin-right: 0.5rem;
        }
        
        .nav-link {
            color: var(--text-secondary);
            padding: 0.75rem 1rem;
            margin-bottom: 0.5rem;
            border-radius: 0.5rem;
            display: flex;
            align-items: center;
            transition: all 0.2s ease;
        }
        
        .nav-link:hover {
            background: rgba(99, 102, 241, 0.1);
            color: var(--text-primary);
        }
        
        .nav-link.active {
            background: var(--primary);
            color: white;
        }
        
        .nav-link i {
            width: 20px;
            margin-right: 0.75rem;
            text-align: center;
        }
        
        .sidebar {
            background: var(--sidebar-bg);
            padding: 1.5rem;
            border-radius: 1rem;
            margin-bottom: 2rem;
        }
        
        .topbar {
            background: var(--card-bg);
            border-radius: 1rem;
            padding: 1rem 1.5rem;
            margin-bottom: 2rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
        }
        
        .alert {
            border-radius: 0.5rem;
            border: none;
        }
    </style>
</head>
<body>
    <div class="container-fluid">
        <div class="row">
            <div class="col-md-3">
                <div class="sidebar">
                    <div class="sidebar-header mb-4">
                        <div class="logo d-flex align-items-center">
                            <i class="fas fa-paper-plane me-2"></i>
                            <h4 class="mb-0">Uhuru Mailer</h4>
                        </div>
                    </div>
                    <ul class="nav flex-column">
                        <li class="nav-item">
                            <a class="nav-link" href="/">
                                <i class="fas fa-tachometer-alt"></i>
                                <span>Dashboard</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/config">
                                <i class="fas fa-cog"></i>
                                <span>Configuration</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link" href="/letter">
                                <i class="fas fa-envelope"></i>
                                <span>Letter</span>
                            </a>
                        </li>
                        <li class="nav-item">
                            <a class="nav-link active" href="/recipients">
                                <i class="fas fa-users"></i>
                                <span>Recipients</span>
                            </a>
                        </li>
                    </ul>
                </div>
            </div>
            <div class="col-md-9">
                <div class="topbar">
                    <div>
                        <h1 class="h3 mb-0">Recipients</h1>
                        <p class="text-secondary mb-0">Email Recipients</p>
                    </div>
                    <div class="d-flex align-items-center">
                        <div class="status-badge ready">
                            <i class="fas fa-circle"></i>
                            Ready
                        </div>
                    </div>
                </div>
                
                {% with messages = get_flashed_messages(with_categories=true) %}
                    {% if messages %}
                        {% for category, message in messages %}
                            <div class="alert alert-{{ 'danger' if category == 'error' else category }} alert-dismissible fade show" role="alert">
                                {{ message }}
                                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
                            </div>
                        {% endfor %}
                    {% endif %}
                {% endwith %}
                
                <div class="row">
                    <div class="col-12">
                        <div class="card">
                            <div class="card-header d-flex justify-content-between align-items-center">
                                <h5 class="mb-0">Email Recipients</h5>
                                <button class="btn btn-outline-primary" onclick="importRecipients()">
                                    <i class="fas fa-upload me-1"></i> Import
                                </button>
                            </div>
                            <div class="card-body">
                                <form method="post" action="/save_recipients">
                                    <div class="mb-3">
                                        <label for="recipients_content" class="form-label">Recipients List (CSV format)</label>
                                        <textarea class="form-control font-monospace" id="recipients_content" name="recipients_content" rows="20">{{ recipients_content }}</textarea>
                                    </div>
                                    <div class="d-flex justify-content-between">
                                        <div>
                                            <small class="text-muted">
                                                <i class="fas fa-info-circle me-1"></i>
                                                Use CSV format with headers. The first column must be 'email'.
                                            </small>
                                        </div>
                                        <button type="submit" class="btn btn-primary">
                                            <i class="fas fa-save me-1"></i> Save Recipients
                                        </button>
                                    </div>
                                </form>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        // Import recipients
        function importRecipients() {
            const input = document.createElement('input');
            input.type = 'file';
            input.accept = '.csv';
            input.onchange = function() {
                const file = input.files[0];
                const reader = new FileReader();
                reader.onload = function() {
                    document.getElementById('recipients_content').value = reader.result;
                };
                reader.readAsText(file);
            };
            input.click();
        }
    </script>
</body>
</html>
""", recipients_content=recipients_content)

@app.route('/save_recipients', methods=['POST'])
def save_recipients():
    recipients_content = request.form.get('recipients_content')
    
    with open('recipients.csv', 'w', encoding='utf-8') as f:
        f.write(recipients_content)
    
    flash('Recipients saved successfully!', 'success')
    return redirect('/recipients')

@app.route('/send', methods=['POST'])
def send_emails():
    global mailer_status
    
    # Get options from form
    dry_run = 'dry_run' in request.form
    skip_sent = 'skip_sent' in request.form
    campaign_name = request.form.get('campaign_name', 'Campaign ' + str(len(campaign_history) + 1))
    
    # Check if required files exist
    if not os.path.exists('config.ini'):
        flash('Configuration file not found. Please configure SMTP settings first.', 'error')
        return redirect('/')
    
    if not os.path.exists('letter.html'):
        flash('Letter file not found. Please create a letter template.', 'error')
        return redirect('/')
    
    if not os.path.exists('recipients.csv'):
        flash('Recipients file not found. Please add recipients.', 'error')
        return redirect('/')
    
    # Check if already running
    if mailer_status['running']:
        flash('A campaign is already running. Please wait or stop it first.', 'warning')
        return redirect('/')
    
    # Reset stop flag
    mailer_status['stop_requested'] = False
    
    # Create campaign record with a unique ID for tracking
    campaign_id = uuid.uuid4().hex[:12]
    campaign = {
        'id':         campaign_id,
        'name':       campaign_name,
        'start_time': datetime.now(),
        'status':     'running',
        'total':      0,
        'success':    0,
        'failed':     0,
        'skipped':    0,
        'rate_limited': 0,
    }

    campaign_history.append(campaign)
    mailer_status['current_campaign'] = campaign

    # Reset status
    mailer_status['running'] = True
    mailer_status['progress'] = 0
    mailer_status['success'] = 0
    mailer_status['failed'] = 0
    mailer_status['skipped'] = 0
    mailer_status['rate_limited'] = 0
    mailer_status['logs'] = []

    # Start sending in a separate thread
    thread = threading.Thread(target=send_emails_thread, args=(dry_run, skip_sent, campaign))
    thread.daemon = True
    thread.start()
    
    flash('Email sending started!', 'success')
    return redirect('/')

def send_emails_thread(dry_run, skip_sent, campaign):
    global mailer_status
    
    try:
        # Initialize mailer
        mailer = UhuruMailer2026(config_file='config.ini')
        
        # Load recipients to get total count
        recipients = mailer._load_recipients('recipients.csv')
        mailer_status["total"] = len(recipients)
        campaign['total'] = len(recipients)
        
        # Check if SOCKS5 is configured
        proxy_info = ""
        if mailer.socks_config['enabled']:
            proxy_info = f" via SOCKS5 proxy {mailer.socks_config['host']}:{mailer.socks_config['port']}"
        
        # Add start log
        mailer_status['logs'].append({
            'timestamp': datetime.now(),
            'message': f"Campaign '{campaign['name']}' started{proxy_info}. {'DRY RUN - ' if dry_run else ''}Sending to {len(recipients)} recipients."
        })
        
        # Resolve tracking base URL (prefer env var, fall back to request origin)
        base_url = TRACKING_BASE_URL

        # Send emails
        summary = mailer.send_bulk_emails(
            recipients_file='recipients.csv',
            html_file='letter.html',
            dry_run=dry_run,
            skip_sent=skip_sent,
            campaign_id=campaign.get('id'),
            tracking_base_url=base_url,
        )
        
        # Update final status
        mailer_status["success"] = summary["success"]
        mailer_status["failed"] = summary["failed"]
        mailer_status["skipped"] = summary["skipped"]
        mailer_status["rate_limited"] = summary["rate_limited"]
        
        # Update campaign
        campaign['success'] = summary["success"]
        campaign['failed'] = summary["failed"]
        campaign['skipped'] = summary["skipped"]
        campaign['rate_limited'] = summary["rate_limited"]
        campaign['end_time'] = datetime.now()
        campaign['status'] = 'completed'
        
        # Add completion log
        mailer_status['logs'].append({
            'timestamp': datetime.now(),
            'message': f"Campaign completed: {summary['success']} sent, {summary['failed']} failed, {summary['skipped']} skipped"
        })
        
    except Exception as e:
        # Update status with error
        mailer_status['logs'].append({
            'timestamp': datetime.now(),
            'message': f"Error: {str(e)}"
        })
        campaign['status'] = 'failed'
        campaign['error'] = str(e)
        campaign['end_time'] = datetime.now()
    finally:
        # Update final status
        mailer_status["running"] = False
        mailer_status["stop_requested"] = False
        mailer_status["current_recipient"] = ""

@app.route('/stop')
def stop_campaign():
    global mailer_status
    
    # Set flag to stop the campaign
    mailer_status['stop_requested'] = True
    mailer_status["running"] = False
    
    # Add stop log
    mailer_status['logs'].append({
        'timestamp': datetime.now(),
        'message': "Campaign stopped by user"
    })
    
    # Update current campaign if exists
    if mailer_status.get("current_campaign"):
        mailer_status["current_campaign"]["status"] = "stopped"
        mailer_status["current_campaign"]["end_time"] = datetime.now()
    
    flash('Campaign stopped!', 'success')
    return redirect('/')

@app.route('/status')
def status():
    return jsonify({
        'running': mailer_status['running'],
        'progress': mailer_status['progress'],
        'total': mailer_status['total'],
        'success': mailer_status['success'],
        'failed': mailer_status['failed'],
        'skipped': mailer_status['skipped']
    })

# ---------------------------------------------------------------------------
# Tracking endpoints
# ---------------------------------------------------------------------------

@app.route('/t/o/<token>')
def track_open(token):
    """Open-tracking pixel — called when the email is rendered in a client."""
    ip = request.headers.get('X-Forwarded-For', request.remote_addr).split(',')[0].strip()
    ua = request.headers.get('User-Agent', '')
    _tracker.record_event(token, 'open', ip, ua)
    return Response(
        _tracker.PIXEL_GIF,
        mimetype='image/gif',
        headers={
            'Cache-Control': 'no-store, no-cache, must-revalidate',
            'Pragma': 'no-cache',
        },
    )


@app.route('/t/c/<token>')
def track_click(token):
    """Click-redirect — rewrites all links in the email through here."""
    destination = request.args.get('u', '/')
    ip = request.headers.get('X-Forwarded-For', request.remote_addr).split(',')[0].strip()
    ua = request.headers.get('User-Agent', '')
    _tracker.record_event(token, 'click', ip, ua, destination)
    return redirect(destination)


# ---------------------------------------------------------------------------
# Real-time SSE stream
# ---------------------------------------------------------------------------

@app.route('/track/stream')
def track_stream():
    """Server-Sent Events — dashboard subscribes here for live open/click notifications."""
    return Response(
        stream_with_context(_tracker.sse_stream()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        },
    )


# ---------------------------------------------------------------------------
# Analytics API
# ---------------------------------------------------------------------------

@app.route('/api/tracking')
def api_tracking_all():
    return jsonify(_tracker.get_all_stats())


@app.route('/api/tracking/<campaign_id>')
def api_tracking_campaign(campaign_id):
    return jsonify(_tracker.get_campaign_stats(campaign_id))


# ---------------------------------------------------------------------------
# Claude AI content generation
# ---------------------------------------------------------------------------

@app.route('/ai/generate', methods=['POST'])
def ai_generate():
    """Generate a complete HTML email using Claude AI."""
    if not CLAUDE_AVAILABLE:
        return jsonify({'ok': False, 'error': 'anthropic package not installed. Run: pip install anthropic'}), 400

    api_key = os.environ.get('ANTHROPIC_API_KEY', '').strip()
    if not api_key:
        return jsonify({'ok': False, 'error': 'ANTHROPIC_API_KEY env var not set'}), 400

    body = request.get_json(silent=True) or {}
    email_type  = body.get('type', 'newsletter')
    tone        = body.get('tone', 'professional')
    topic       = body.get('topic', 'company update')
    brand_name  = body.get('brand', 'Your Company')
    brand_color = body.get('color', '#1a4d6b')

    prompt = f"""Write a complete, production-ready HTML email for a {email_type}.

Details:
- Brand / company name: {brand_name}
- Primary brand colour: {brand_color}
- Tone: {tone}
- Topic / message: {topic}
- Personalisation placeholders to include: {{first_name}}, {{last_name}}, {{company}}
- CTA button that links to: https://yourcompany.com (placeholder)

Requirements:
- Inline CSS only (no <style> blocks) — required for email clients
- Max width 600 px, centred with a wrapper table
- Header with brand name and brand colour
- Body text section (2-3 short paragraphs)
- One prominent CTA button
- Footer with unsubscribe link placeholder: https://yourcompany.com/unsubscribe
- No Lorem Ipsum — write real, engaging copy that fits the topic
- Output ONLY the raw HTML, no markdown fences, no explanation"""

    try:
        client = _anthropic.Anthropic(api_key=api_key)
        msg = client.messages.create(
            model='claude-sonnet-4-6',
            max_tokens=4096,
            messages=[{'role': 'user', 'content': prompt}],
        )
        html = msg.content[0].text.strip()
        # Strip markdown fences if the model wraps anyway
        if html.startswith('```'):
            html = '\n'.join(html.split('\n')[1:])
        if html.endswith('```'):
            html = '\n'.join(html.split('\n')[:-1])
        return jsonify({'ok': True, 'html': html})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500


# ---------------------------------------------------------------------------
# Tracking analytics page
# ---------------------------------------------------------------------------

@app.route('/analytics')
def analytics_page():
    stats = _tracker.get_all_stats()
    campaigns = campaign_history[-20:]
    return render_template_string("""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0"/>
  <title>Uhuru Mailer — Analytics</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet"/>
  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css"/>
  <style>
    :root{--primary:#6366f1;--dark:#1e293b;--darker:#0f172a;--card:#334155;--border:#475569;--txt:#f1f5f9;--txt2:#94a3b8}
    body{background:var(--darker);color:var(--txt);font-family:'Inter',sans-serif;padding:2rem}
    .card{background:var(--card);border:1px solid var(--border);border-radius:1rem;padding:1.5rem;margin-bottom:1.5rem}
    .metric{font-size:2.5rem;font-weight:700;color:var(--primary)}
    .badge-open{background:rgba(16,185,129,.2);color:#10b981;padding:.25rem .75rem;border-radius:1rem;font-size:.75rem}
    .badge-click{background:rgba(99,102,241,.2);color:#818cf8;padding:.25rem .75rem;border-radius:1rem;font-size:.75rem}
    table{width:100%;color:var(--txt);font-size:.85rem}
    th{color:var(--txt2);border-bottom:1px solid var(--border);padding:.5rem}
    td{border-bottom:1px solid rgba(255,255,255,.05);padding:.5rem}
    a{color:var(--primary)}
    .topbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:2rem}
    h1{font-size:1.5rem;margin:0}
  </style>
</head>
<body>
  <div class="topbar">
    <h1><i class="fas fa-chart-line me-2"></i>Analytics</h1>
    <a href="/" class="btn btn-sm btn-outline-light"><i class="fas fa-arrow-left me-1"></i>Dashboard</a>
  </div>

  <div class="row g-3 mb-4">
    <div class="col-md-3">
      <div class="card text-center">
        <div class="metric">{{ stats.total_unique_opens }}</div>
        <div style="color:var(--txt2)">Unique Opens</div>
      </div>
    </div>
    <div class="col-md-3">
      <div class="card text-center">
        <div class="metric" style="color:#10b981">{{ stats.total_unique_clicks }}</div>
        <div style="color:var(--txt2)">Unique Clicks</div>
      </div>
    </div>
    <div class="col-md-3">
      <div class="card text-center">
        <div class="metric" style="color:#f59e0b">{{ campaigns|length }}</div>
        <div style="color:var(--txt2)">Campaigns</div>
      </div>
    </div>
    <div class="col-md-3">
      <div class="card text-center">
        <div class="metric" style="color:#ef4444">
          {{ "%.0f"|format(stats.total_unique_opens / [campaigns|sum(attribute='success'),1]|max * 100) if campaigns else 0 }}%
        </div>
        <div style="color:var(--txt2)">Open Rate</div>
      </div>
    </div>
  </div>

  <div class="card">
    <h5 class="mb-3">Live Event Feed <span id="live-dot" style="display:inline-block;width:8px;height:8px;background:#10b981;border-radius:50%;margin-left:.5rem"></span></h5>
    <table>
      <thead><tr><th>Time</th><th>Email</th><th>Event</th><th>Campaign</th><th>URL</th></tr></thead>
      <tbody id="feed-body">
        {% for e in stats.recent %}
        <tr>
          <td>{{ e.time }}</td>
          <td>{{ e.email }}</td>
          <td><span class="badge-{{ e.type }}">{{ e.type }}</span></td>
          <td style="color:var(--txt2)">{{ e.campaign }}</td>
          <td style="color:var(--txt2);max-width:200px;overflow:hidden;text-overflow:ellipsis">{{ e.url or '—' }}</td>
        </tr>
        {% else %}
        <tr><td colspan="5" style="text-align:center;color:var(--txt2)">No events yet — send a campaign to start tracking</td></tr>
        {% endfor %}
      </tbody>
    </table>
  </div>

  <div class="card">
    <h5 class="mb-3">By Campaign</h5>
    <table>
      <thead><tr><th>Campaign ID</th><th>Unique Opens</th><th>Unique Clicks</th></tr></thead>
      <tbody>
        {% for c in stats.by_campaign %}
        <tr>
          <td>{{ c.campaign }}</td>
          <td><span class="badge-open">{{ c.opens }}</span></td>
          <td><span class="badge-click">{{ c.clicks }}</span></td>
        </tr>
        {% else %}
        <tr><td colspan="3" style="text-align:center;color:var(--txt2)">No data yet</td></tr>
        {% endfor %}
      </tbody>
    </table>
  </div>

  <script>
    const es = new EventSource('/track/stream');
    const tbody = document.getElementById('feed-body');
    es.onmessage = function(e) {
      const d = JSON.parse(e.data);
      if (d.ping) return;
      const tr = document.createElement('tr');
      tr.innerHTML = `<td>${d.time}</td><td>${d.email}</td>
        <td><span class="badge-${d.type}">${d.type}</span></td>
        <td style="color:var(--txt2)">${d.campaign}</td>
        <td style="color:var(--txt2)">${d.url||'—'}</td>`;
      tr.style.animation = 'none';
      tbody.prepend(tr);
    };
  </script>
</body>
</html>
""", stats=stats, campaigns=campaigns)


def find_free_port():
    """Find a free port to use"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('', 0))
        s.listen(1)
        port = s.getsockname()[1]
    return port

if __name__ == '__main__':
    # Create default files if they don't exist
    if not os.path.exists('config.ini'):
        with open('config.ini', 'w') as f:
            f.write("""[BASICS]
smtpRotation = true
emailsPerSmtp = 50
SendingSpeed = 50
DelayInSeconds = 1
RandomSubject = false
FromName = Your Name
Subject = Your Subject Template

[SMTP.1]
enabled = true
host = smtp.gmail.com
port = 587
secure = true
user = your_email@gmail.com
pass = your_app_password
fromEmail = your_email@gmail.com
allowPooling = true

[SOCKS5]
enabled = false
host = 127.0.0.1
port = 1080
user = 
pass = """)
    
    if not os.path.exists('letter.html'):
        with open('letter.html', 'w', encoding='utf-8') as f:
            f.write("""<!DOCTYPE html>
<html>
<head>
    <title>Email Template</title>
    <style>
        body { font-family: Arial, sans-serif; margin: 0; padding: 20px; }
        .container { max-width: 600px; margin: 0 auto; }
    </style>
</head>
<body>
    <div class="container">
        <h2>Special Offer Just for You!</h2>
        <p>Dear {first_name} {last_name},</p>
        <p>This is your email content. You can use placeholders like {company}, {department}, etc.</p>
        <p>Best regards,<br>Your Name</p>
    </div>
</body>
</html>""")
    
    if not os.path.exists('recipients.csv'):
        with open('recipients.csv', 'w', encoding='utf-8') as f:
            f.write("""email,first_name,last_name,company,department
john.doe@example.com,John,Doe,Acme Corp,Finance
jane.smith@example.com,Jane,Smith,Tech Solutions,Marketing
bob.johnson@example.com,Bob,Johnson,Global Industries,HR""")
    
    # Detect LAN IP (prefer physical interface over VPN)
    import subprocess as _sp
    lan_ip = "127.0.0.1"
    for _iface in ("en0", "en1", "en2", "eth0"):
        try:
            _out = _sp.check_output(["ipconfig", "getifaddr", _iface],
                                    stderr=_sp.DEVNULL).decode().strip()
            if _out:
                lan_ip = _out
                break
        except Exception:
            continue

    port = find_free_port()

    print("=" * 60)
    print("Uhuru Mailer 2026 - Web UI")
    print("=" * 60)
    print(f"  Local   : http://localhost:{port}")
    print(f"  Network : http://{lan_ip}:{port}")
    print("=" * 60)

    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)