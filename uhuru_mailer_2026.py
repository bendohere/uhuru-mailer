#!/usr/bin/env python3
"""
Uhuru Mailer 2026 - Advanced Bulk Email System with Single-Line Configuration

A next-generation bulk email sender with AI-powered optimization, single-line configuration,
and advanced deliverability features for Microsoft 365 and other SMTP environments.
"""

import os
import sys
import csv
import json
import smtplib
import logging
import argparse
import random
import time
import base64
import hashlib
import secrets
import re
import ssl
import sqlite3
import itertools
import threading
import queue
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.application import MIMEApplication
from email import encoders
from email.utils import formataddr, parseaddr, make_msgid, formatdate
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Union, Any
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed
import configparser

# 2026 imports for enhanced functionality
try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    ENCRYPTION_AVAILABLE = True
except ImportError:
    ENCRYPTION_AVAILABLE = False

try:
    import questionary
    INTERACTIVE_AVAILABLE = True
except ImportError:
    INTERACTIVE_AVAILABLE = False

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    HTTP_AVAILABLE = True
except ImportError:
    HTTP_AVAILABLE = False

try:
    import dkim
    DKIM_AVAILABLE = True
except ImportError:
    DKIM_AVAILABLE = False

# Constants for 2026
DEFAULT_SMTP_PORT = 587
MAX_RETRIES = 3
RETRY_BACKOFF_FACTOR = 2
DEFAULT_BATCH_SIZE = 10
THREAD_POOL_SIZE = 3

# Setup logging for 2026
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("uhuru_mailer_2026.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("uhuru_mailer_2026")


@dataclass
class SMTPServerConfig:
    """Configuration for an SMTP server"""
    host: str
    port: int
    username: str
    password: str = ""
    from_email: str = ""
    use_tls: bool = True
    enabled: bool = True
    max_per_minute: int = 30
    max_per_day: int = 10000
    emails_per_rotation: int = 50
    allow_pooling: bool = True
    
    def __post_init__(self):
        if not self.from_email:
            self.from_email = self.username


@dataclass
class ProxyConfig:
    """Configuration for a proxy server"""
    use_proxy: bool = False
    proxy_type: str = "AUTO"  # AUTO, SOCKS5, HTTP
    host: str = "127.0.0.1"
    port: int = 9050
    username: str = ""
    password: str = ""


@dataclass
class SubjectConfig:
    """Configuration for subject rotation"""
    use_random: bool = False
    subjects: List[str] = field(default_factory=list)
    subject_template: str = ""
    
    def get_subject(self, recipient_data: Dict[str, str] = None) -> str:
        """Get a subject based on configuration"""
        if self.use_random and self.subjects:
            return random.choice(self.subjects)
        elif self.subject_template:
            # Process template with recipient data
            subject = self.subject_template
            if recipient_data:
                for key, value in recipient_data.items():
                    placeholder = f"{{{key}}}"
                    if placeholder in subject:
                        subject = subject.replace(placeholder, str(value))
            
            # Process special placeholders
            subject = self._process_special_placeholders(subject)
            return subject
        elif self.subjects:
            # Rotate through subjects
            if not hasattr(self, '_subject_index'):
                self._subject_index = 0
            subject = self.subjects[self._subject_index]
            self._subject_index = (self._subject_index + 1) % len(self.subjects)
            return subject
        else:
            return "No Subject"
    
    def _process_special_placeholders(self, text: str) -> str:
        """Process special placeholders like LINXDATEONLY1, RNUM3, etc."""
        now = datetime.now()
        
        # Date placeholders
        text = text.replace("LINXDATEONLY1", now.strftime("%Y-%m-%d"))
        text = text.replace("LINXYEAR04", now.strftime("%Y"))
        text = text.replace("LINXDAYRNUM6", str(random.randint(100000, 999999)))
        
        # Random number placeholders
        text = re.sub(r'RNUM(\d+)', lambda m: str(random.randint(10**(int(m.group(1))-1), 
                                                         10**int(m.group(1))-1)), text)
        
        # Random string placeholders
        text = re.sub(r'RSTRING(\d+)', lambda m: ''.join(random.choices(
            'ABCDEFGHIJKLMNOPQRSTUVWXYZ', k=int(m.group(1)))), text)
        
        # Random link placeholder
        text = text.replace("LINXRANDOMLINK", f"https://example.com/{random.randint(10000, 99999)}")
        
        return text


@dataclass
class AttachmentConfig:
    """Configuration for email attachments"""
    html_filename: str = ""
    pdf_filename: str = ""
    pdf_password: str = ""
    msword_filename: str = ""
    powerpoint_filename: str = ""
    voice_filename: str = ""
    zip_filename: str = ""
    zip_password: str = "12345"
    eml_filename: str = ""
    eml_from: str = ""
    eml_subject: str = ""
    upload_filename: str = ""


@dataclass
class DKIMConfig:
    """DKIM signing configuration"""
    enabled: bool = False
    selector: str = "mail"
    domain: str = ""
    private_key_file: str = "dkim_private.key"


@dataclass
class MailerConfig:
    """Complete mailer configuration from single line"""
    # SMTP servers
    smtp_servers: List[SMTPServerConfig] = field(default_factory=list)
    
    # Proxy servers
    proxy_servers: List[ProxyConfig] = field(default_factory=list)
    
    # Sender info
    from_name: str = ""
    from_email: str = ""
    
    # Subject configuration
    subject_config: SubjectConfig = field(default_factory=SubjectConfig)
    
    # CC/BCC
    cc: List[str] = field(default_factory=list)
    bcc: List[str] = field(default_factory=list)
    reply_to: str = ""
    
    # Throttling
    smtp_rotation: bool = True
    emails_per_smtp: int = 50
    sending_speed: int = 50
    delay_in_seconds: int = 1
    
    # Attachments
    attachments: AttachmentConfig = field(default_factory=AttachmentConfig)
    
    # Custom headers
    custom_headers: Dict[str, str] = field(default_factory=dict)
    
    # DKIM signing
    dkim_config: DKIMConfig = field(default_factory=DKIMConfig)

    # Unsubscribe URL (required for bulk sender compliance)
    list_unsubscribe_url: str = ""

    # Advanced options
    use_threads: bool = True
    thread_pool_size: int = 3
    dry_run: bool = False
    
    @classmethod
    def from_ini_string(cls, ini_string: str) -> 'MailerConfig':
        """Parse configuration from an INI-style string"""
        config = cls()
        
        # Create a config parser
        parser = configparser.ConfigParser()
        parser.read_string(ini_string)
        
        # Parse SMTP servers
        for section_name in parser.sections():
            if section_name.startswith("SMTP.") and parser.getboolean(section_name, "enabled", fallback=True):
                smtp_config = SMTPServerConfig(
                    host=parser.get(section_name, "host"),
                    port=parser.getint(section_name, "port", fallback=587),
                    username=parser.get(section_name, "user"),
                    password=parser.get(section_name, "pass", fallback=""),
                    from_email=parser.get(section_name, "fromEmail", fallback=""),
                    use_tls=parser.getboolean(section_name, "secure", fallback=True),
                    enabled=parser.getboolean(section_name, "enabled", fallback=True),
                    emails_per_rotation=parser.getint(section_name, "emailsPerSmtp", fallback=50),
                    allow_pooling=parser.getboolean(section_name, "allowPooling", fallback=True)
                )
                config.smtp_servers.append(smtp_config)
        
        # Parse proxy servers
        for section_name in parser.sections():
            if section_name.startswith("PROXY.") and parser.getboolean(section_name, "useProxy", fallback=False):
                proxy_config = ProxyConfig(
                    use_proxy=parser.getboolean(section_name, "useProxy", fallback=False),
                    proxy_type=parser.get(section_name, "type", fallback="AUTO"),
                    host=parser.get(section_name, "host", fallback="127.0.0.1"),
                    port=parser.getint(section_name, "port", fallback=9050),
                    username=parser.get(section_name, "username", fallback=""),
                    password=parser.get(section_name, "password", fallback="")
                )
                config.proxy_servers.append(proxy_config)
        
        # Parse basics
        if parser.has_section("BASICS"):
            config.smtp_rotation = parser.getboolean("BASICS", "smtpRotation", fallback=True)
            config.emails_per_smtp = parser.getint("BASICS", "emailsPerSmtp", fallback=50)
            config.sending_speed = parser.getint("BASICS", "SendingSpeed", fallback=50)
            config.delay_in_seconds = parser.getint("BASICS", "DelayInSeconds", fallback=1)
            config.subject_config.use_random = parser.getboolean("BASICS", "RandomSubject", fallback=False)
            config.from_name = parser.get("BASICS", "FromName", fallback="")
            
            # Subject template
            if parser.has_option("BASICS", "Subject"):
                config.subject_config.subject_template = parser.get("BASICS", "Subject")
        
        # Parse subjects
        if parser.has_section("SUBJECTS"):
            subjects = []
            for option in parser.options("SUBJECTS"):
                subjects.append(parser.get("SUBJECTS", option))
            config.subject_config.subjects = subjects
        
        # Parse attachments
        if parser.has_section("HTML"):
            config.attachments.html_filename = parser.get("HTML", "filename", fallback="")
        
        if parser.has_section("PDF"):
            config.attachments.pdf_filename = parser.get("PDF", "filename", fallback="")
            config.attachments.pdf_password = parser.get("PDF", "pdfPassword", fallback="")
        
        if parser.has_section("MSWORD"):
            config.attachments.msword_filename = parser.get("MSWORD", "filename", fallback="")
        
        if parser.has_section("POWERPOINT"):
            config.attachments.powerpoint_filename = parser.get("POWERPOINT", "filename", fallback="")
        
        if parser.has_section("VOICE"):
            config.attachments.voice_filename = parser.get("VOICE", "filename", fallback="")
        
        if parser.has_section("ZIP"):
            config.attachments.zip_filename = parser.get("ZIP", "filename", fallback="")
            config.attachments.zip_password = parser.get("ZIP", "zipPassword", fallback="12345")
        
        if parser.has_section("EML"):
            config.attachments.eml_filename = parser.get("EML", "filename", fallback="")
            config.attachments.eml_from = parser.get("EML", "emlFrom", fallback="")
            config.attachments.eml_subject = parser.get("EML", "emlSubject", fallback="")
        
        if parser.has_section("UPLOADFILE"):
            config.attachments.upload_filename = parser.get("UPLOADFILE", "filename", fallback="")
        
        # Parse mail config
        if parser.has_section("MAILCONFIG"):
            config.cc = [email.strip() for email in parser.get("MAILCONFIG", "cc", fallback="").split(",") if email.strip()]
            config.bcc = [email.strip() for email in parser.get("MAILCONFIG", "bcc", fallback="").split(",") if email.strip()]
            config.reply_to = parser.get("MAILCONFIG", "replyTo", fallback="")
            config.list_unsubscribe_url = parser.get("MAILCONFIG", "listUnsubscribeUrl", fallback="")

        # Parse DKIM config
        if parser.has_section("DKIM"):
            config.dkim_config = DKIMConfig(
                enabled=parser.getboolean("DKIM", "enabled", fallback=False),
                selector=parser.get("DKIM", "selector", fallback="mail"),
                domain=parser.get("DKIM", "domain", fallback=""),
                private_key_file=parser.get("DKIM", "privateKeyFile", fallback="dkim_private.key"),
            )
        
        # Parse custom headers
        if parser.has_section("CUSTOMHEADERS"):
            for option in parser.options("CUSTOMHEADERS"):
                config.custom_headers[option] = parser.get("CUSTOMHEADERS", option)
        
        # Set default from email if not specified
        if not config.from_email and config.smtp_servers:
            config.from_email = config.smtp_servers[0].from_email
        
        return config


class SMTPServer:
    """Class to represent an SMTP server with connection management"""
    
    def __init__(self, config: SMTPServerConfig):
        self.config = config
        self.smtp = None
        self.last_used = None
        self.daily_count = 0
        self.minute_count = 0
        self.rotation_count = 0
        self.last_minute_reset = datetime.now()
        self.last_day_reset = datetime.now().date()
        self.is_available = True
        self.error_count = 0
        
    def connect(self) -> bool:
        """Connect to the SMTP server"""
        try:
            # Create SMTP connection
            self.smtp = smtplib.SMTP(self.config.host, self.config.port)
            self.smtp.set_debuglevel(0)  # Set to 1 for debugging
            
            # Start TLS if required
            if self.config.use_tls:
                self.smtp.starttls()
            
            # Authenticate (skip for unauthenticated relays)
            if self.config.username:
                self.smtp.login(self.config.username, self.config.password)
            
            self.is_available = True
            logger.info(f"Connected to SMTP server: {self.config.host}")
            return True
        except Exception as e:
            logger.error(f"Error connecting to SMTP server {self.config.host}: {e}")
            self.is_available = False
            self.error_count += 1
            return False
    
    def disconnect(self):
        """Close SMTP connection"""
        if self.smtp:
            try:
                self.smtp.quit()
            except Exception as e:
                logger.error(f"Error closing SMTP connection: {e}")
            finally:
                self.smtp = None
    
    def check_limits(self) -> bool:
        """Check if server has reached its sending limits"""
        now = datetime.now()
        today = now.date()
        
        # Reset daily count if it's a new day
        if self.last_day_reset < today:
            self.daily_count = 0
            self.last_day_reset = today
            
        # Reset minute count if a minute has passed
        if (now - self.last_minute_reset).total_seconds() >= 60:
            self.minute_count = 0
            self.last_minute_reset = now
            
        # Check if we've exceeded rotation limit
        if self.config.emails_per_rotation > 0 and self.rotation_count >= self.config.emails_per_rotation:
            logger.info(f"Server {self.config.host} has reached rotation limit of {self.config.emails_per_rotation} emails")
            return False
            
        # Check if we've exceeded limits
        if self.daily_count >= self.config.max_per_day:
            logger.warning(f"Server {self.config.host} has reached daily limit of {self.config.max_per_day} recipients")
            return False
            
        if self.minute_count >= self.config.max_per_minute:
            logger.warning(f"Server {self.config.host} has reached minute limit of {self.config.max_per_minute} messages")
            return False
            
        return True
    
    def send_message(self, msg: Union[MIMEMultipart, bytes], recipients: List[str],
                     from_addr: str = None) -> Tuple[bool, str]:
        """Send a message through this server"""
        if not self.smtp or not self.is_available:
            if not self.connect():
                return False, "Failed to connect to SMTP server"

        try:
            if isinstance(msg, bytes):
                self.smtp.sendmail(from_addr or self.config.from_email or self.config.username,
                                   recipients, msg)
            else:
                self.smtp.send_message(msg, to_addrs=recipients)
            self.last_used = datetime.now()
            self.daily_count += len(recipients)
            self.minute_count += 1
            self.rotation_count += 1
            return True, "Message sent successfully"
        except Exception as e:
            self.error_count += 1
            logger.error(f"Error sending message through {self.config.host}: {e}")
            
            # Mark server as unavailable if it has too many errors
            if self.error_count >= 5:
                self.is_available = False
                logger.warning(f"Server {self.config.host} marked as unavailable due to repeated errors")
                
            return False, str(e)


class UhuruMailer2026:
    """2026 version of Uhuru Mailer with single-line configuration"""
    
    def __init__(self, config_string: str = None, config_file: str = None):
        """Initialize the mailer with configuration"""
        if config_string:
            self.config = MailerConfig.from_ini_string(config_string)
        elif config_file:
            with open(config_file, 'r') as f:
                config_string = f.read()
            self.config = MailerConfig.from_ini_string(config_string)
        else:
            self.config = MailerConfig()
            
        self.smtp_servers = [SMTPServer(config) for config in self.config.smtp_servers]
        self.current_server_index = 0
        self.sent_log_db = "uhuru_sent_log_2026.db"
        self._init_db()
        
    def _init_db(self):
        """Initialize the SQLite database for sent logs"""
        try:
            conn = sqlite3.connect(self.sent_log_db)
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS sent_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    recipient TEXT,
                    status TEXT,
                    message_id TEXT,
                    error_message TEXT,
                    smtp_server TEXT,
                    subject TEXT,
                    UNIQUE(recipient, message_id)
                )
            ''')
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error initializing database: {e}")
            sys.exit(1)
    
    def _log_sent_email(self, recipient: str, status: str, message_id: str = None, 
                        error_message: str = None, smtp_server: str = None, subject: str = None):
        """Log a sent email to the database"""
        try:
            conn = sqlite3.connect(self.sent_log_db)
            cursor = conn.cursor()
            timestamp = datetime.now().isoformat()
            
            cursor.execute(
                "INSERT OR REPLACE INTO sent_log (timestamp, recipient, status, message_id, error_message, smtp_server, subject) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (timestamp, recipient, status, message_id, error_message, smtp_server, subject)
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error logging sent email: {e}")
    
    def _check_if_sent(self, recipient: str) -> bool:
        """Check if an email has already been sent to this recipient"""
        try:
            conn = sqlite3.connect(self.sent_log_db)
            cursor = conn.cursor()
            
            cursor.execute("SELECT COUNT(*) FROM sent_log WHERE recipient = ?", (recipient,))
            count = cursor.fetchone()[0]
            conn.close()
            return count > 0
        except Exception as e:
            logger.error(f"Error checking if email was sent: {e}")
            return False
    
    def _get_available_server(self) -> Optional[SMTPServer]:
        """Get an available SMTP server that hasn't reached its limits"""
        # Find available servers that haven't reached limits
        available_servers = []
        for server in self.smtp_servers:
            if server.config.enabled and server.is_available and server.check_limits():
                available_servers.append(server)
                
        if not available_servers:
            # If no available servers, try to reset and reconnect
            for server in self.smtp_servers:
                if server.config.enabled and not server.is_available:
                    server.error_count = 0  # Reset error count
                    server.rotation_count = 0  # Reset rotation count
                    server.connect()  # Try to reconnect
                    if server.is_available and server.check_limits():
                        available_servers.append(server)
                        
        if not available_servers:
            logger.error("No available SMTP servers")
            return None
            
        # Select server with the least usage in the current rotation
        selected_server = min(available_servers, key=lambda s: s.rotation_count)
        logger.debug(f"Selected SMTP server: {selected_server.config.host} (rotation count: {selected_server.rotation_count})")
        
        return selected_server
    
    def _validate_email(self, email: str) -> bool:
        """Validate email address format"""
        pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        return bool(re.match(pattern, email))
    
    def _load_recipients(self, recipients_file: str) -> List[Dict]:
        """Load recipients from CSV or JSON file"""
        try:
            if not os.path.exists(recipients_file):
                logger.error(f"Recipients file {recipients_file} not found.")
                return []
                
            with open(recipients_file, 'r', encoding='utf-8') as f:
                if recipients_file.endswith('.csv'):
                    reader = csv.DictReader(f)
                    return list(reader)
                elif recipients_file.endswith('.json'):
                    return json.load(f)
                else:
                    logger.error("Unsupported recipients file format. Use .csv or .json")
                    return []
        except Exception as e:
            logger.error(f"Error loading recipients: {e}")
            return []
    
    def _create_message(self, recipient: Dict, subject: str, html_body: str, 
                       text_body: str, attachments: List[str]) -> MIMEMultipart:
        """Create email message with all parts"""
        recipient_email = recipient.get('email', '')
        
        # Create message
        msg = MIMEMultipart('mixed')
        msg['Subject'] = subject
        msg['From'] = formataddr((self.config.from_name, self.config.from_email))
        msg['To'] = recipient_email

        # Message-ID domain must match the From domain for DMARC alignment
        from_domain = self.config.from_email.split('@')[1] if '@' in self.config.from_email else 'localhost'
        msg['Message-ID'] = make_msgid(domain=from_domain)
        msg['Date'] = formatdate(localtime=True)
        msg['MIME-Version'] = '1.0'

        # Bulk-sender compliance headers (required by Gmail/Yahoo for >5k/day)
        msg['Precedence'] = 'bulk'
        msg['X-Mailer'] = 'Uhuru Mailer 2026'
        if self.config.list_unsubscribe_url:
            msg['List-Unsubscribe'] = f'<{self.config.list_unsubscribe_url}>'
            msg['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'

        # Add Reply-To if specified
        if self.config.reply_to:
            msg['Reply-To'] = self.config.reply_to

        # Add CC if specified
        if self.config.cc:
            msg['Cc'] = ', '.join(self.config.cc)

        # Add custom headers
        for header_name, header_value in self.config.custom_headers.items():
            msg[header_name] = header_value
        
        # Create alternative part for HTML and plain text
        msg_alt = MIMEMultipart('alternative')
        msg.attach(msg_alt)
        
        # Add plain text part
        if text_body:
            msg_text = MIMEText(text_body, 'plain')
            msg_alt.attach(msg_text)
        
        # Add HTML part
        if html_body:
            msg_html = MIMEText(html_body, 'html')
            msg_alt.attach(msg_html)
        
        # Add attachments
        for attachment_path in attachments:
            if os.path.exists(attachment_path):
                try:
                    with open(attachment_path, 'rb') as f:
                        attachment_data = f.read()
                    
                    # Determine content type
                    filename = os.path.basename(attachment_path)
                    content_type = self._get_content_type(filename)
                    
                    # Create attachment part
                    attachment = MIMEBase(content_type.split('/')[0], content_type.split('/')[1])
                    attachment.set_payload(attachment_data)
                    encoders.encode_base64(attachment)
                    attachment.add_header(
                        'Content-Disposition',
                        f'attachment; filename="{filename}"'
                    )
                    msg.attach(attachment)
                except Exception as e:
                    logger.warning(f"Error adding attachment {attachment_path}: {e}")
            else:
                logger.warning(f"Attachment not found: {attachment_path}")
        
        return msg
    
    def _get_content_type(self, filename: str) -> str:
        """Determine content type based on file extension"""
        extension = os.path.splitext(filename)[1].lower()
        content_types = {
            '.pdf': 'application/pdf',
            '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            '.doc': 'application/msword',
            '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            '.xls': 'application/vnd.ms-excel',
            '.png': 'image/png',
            '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg',
            '.gif': 'image/gif',
            '.txt': 'text/plain',
            '.html': 'text/html',
            '.htm': 'text/html',
            '.wav': 'audio/wav',
            '.zip': 'application/zip',
            '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
            '.ppt': 'application/vnd.ms-powerpoint',
        }
        return content_types.get(extension, 'application/octet-stream')
    
    def _send_email(self, msg: MIMEMultipart, recipient: str) -> Tuple[bool, str, Optional[str]]:
        """Send email with retry logic and error handling"""
        recipients = [recipient]
        
        # Add CC recipients if specified
        if self.config.cc:
            recipients.extend(self.config.cc)
            
        # Add BCC recipients if specified
        if self.config.bcc:
            recipients.extend(self.config.bcc)
            
        # Get an available SMTP server
        server = self._get_available_server()
        if not server:
            return False, "No available SMTP servers", None
            
        message_id = msg.get('Message-ID')
        
        # Sign once — the same signed bytes are reused across retry attempts
        from_addr = parseaddr(msg['From'])[1]
        msg_bytes = self._sign_with_dkim(msg.as_bytes())

        for attempt in range(MAX_RETRIES):
            try:
                success, result = server.send_message(msg_bytes, recipients, from_addr)
                
                if success:
                    return True, "Message sent successfully", server.config.host
                else:
                    # If sending failed, try another server
                    logger.warning(f"Failed to send with server {server.config.host}: {result}")
                    server = self._get_available_server()
                    if not server:
                        return False, "No available SMTP servers after failure", None
                        
            except smtplib.SMTPRecipientsRefused as e:
                logger.error(f"All recipients were refused: {e}")
                return False, f"Recipients refused: {e}", server.config.host
                
            except smtplib.SMTPResponseException as e:
                error_code = e.smtp_code
                error_message = e.smtp_error.decode() if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
                
                # Handle specific errors
                if error_code == 550 and "5.7.1" in error_message:
                    # Access denied, sender not authorized
                    logger.error(f"Access denied: {error_message}")
                    return False, f"Access denied: {error_message}", server.config.host
                    
                elif error_code == 450 and "4.7.500" in error_message:
                    # Access denied, please try again later
                    if attempt < MAX_RETRIES - 1:
                        wait_time = RETRY_BACKOFF_FACTOR ** attempt
                        logger.warning(f"Rate limited, waiting {wait_time} seconds before retry...")
                        time.sleep(wait_time)
                        continue
                    else:
                        return False, f"Rate limited after {MAX_RETRIES} attempts", server.config.host
                        
                elif error_code >= 400 and error_code < 500:
                    # Temporary error, retry
                    if attempt < MAX_RETRIES - 1:
                        wait_time = RETRY_BACKOFF_FACTOR ** attempt
                        logger.warning(f"Temporary error {error_code}, waiting {wait_time} seconds before retry...")
                        time.sleep(wait_time)
                        continue
                    else:
                        return False, f"Temporary error after {MAX_RETRIES} attempts: {error_code} {error_message}", server.config.host
                        
                else:
                    # Permanent error
                    logger.error(f"SMTP error {error_code}: {error_message}")
                    return False, f"SMTP error {error_code}: {error_message}", server.config.host
                    
            except smtplib.SMTPServerDisconnected as e:
                # Connection lost, try to reconnect
                logger.warning(f"Connection lost: {e}")
                server.connect()
                if attempt < MAX_RETRIES - 1:
                    continue
                else:
                    return False, f"Connection lost after {MAX_RETRIES} attempts", server.config.host
                    
            except Exception as e:
                logger.error(f"Unexpected error sending email: {e}")
                return False, f"Unexpected error: {e}", server.config.host
                
        return False, f"Failed after {MAX_RETRIES} attempts", server.config.host
    
    def _sign_with_dkim(self, msg_bytes: bytes) -> bytes:
        """Sign message bytes with DKIM. Returns original bytes if signing is unavailable."""
        dkim_conf = self.config.dkim_config
        if not dkim_conf.enabled:
            return msg_bytes
        if not DKIM_AVAILABLE:
            logger.warning("DKIM enabled but dkimpy not installed — sending unsigned")
            return msg_bytes
        if not dkim_conf.domain:
            logger.warning("DKIM enabled but no domain configured — sending unsigned")
            return msg_bytes
        if not os.path.exists(dkim_conf.private_key_file):
            logger.warning(f"DKIM key file not found: {dkim_conf.private_key_file} — sending unsigned")
            return msg_bytes
        try:
            with open(dkim_conf.private_key_file, 'rb') as f:
                private_key = f.read()
            sig = dkim.sign(
                message=msg_bytes,
                selector=dkim_conf.selector.encode(),
                domain=dkim_conf.domain.encode(),
                privkey=private_key,
                include_headers=[b"from", b"to", b"subject", b"date", b"message-id",
                                  b"mime-version", b"content-type"],
            )
            logger.debug("DKIM signature added")
            return sig + msg_bytes
        except Exception as e:
            logger.warning(f"DKIM signing failed ({e}) — sending unsigned")
            return msg_bytes

    @staticmethod
    def generate_dkim_keys(domain: str, selector: str = "mail", key_dir: str = ".") -> Tuple[str, str, str]:
        """Generate a 2048-bit RSA DKIM key pair and print the required DNS record."""
        if not ENCRYPTION_AVAILABLE:
            raise RuntimeError("cryptography package required — pip install cryptography")
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
        priv_path = os.path.join(key_dir, "dkim_private.key")
        with open(priv_path, 'wb') as f:
            f.write(priv_pem)
        os.chmod(priv_path, 0o600)

        pub_der = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pub_b64 = base64.b64encode(pub_der).decode()

        dns_name = f"{selector}._domainkey.{domain}"
        dns_value = f"v=DKIM1; k=rsa; p={pub_b64}"

        print(f"\n{'='*60}")
        print("DKIM key pair generated")
        print(f"{'='*60}")
        print(f"Private key : {priv_path}  (keep secret, never share)")
        print(f"\nAdd these DNS TXT records to {domain}:")
        print(f"\n  DKIM\n  Name : {dns_name}\n  Value: {dns_value}")
        print(f"\n  SPF\n  Name : {domain}\n  Value: \"v=spf1 include:_spf.google.com ~all\"  (adjust for your mail provider)")
        print(f"\n  DMARC\n  Name : _dmarc.{domain}\n  Value: \"v=DMARC1; p=quarantine; rua=mailto:dmarc@{domain}; adkim=s; aspf=s\"")
        print(f"{'='*60}\n")

        return priv_path, dns_name, dns_value

    def _throttle_send(self):
        if self.config.delay_in_seconds > 0:
            jitter = random.uniform(0, self.config.delay_in_seconds * 0.5)
            delay = self.config.delay_in_seconds + jitter
            logger.debug(f"Throttling: waiting {delay:.2f} seconds")
            time.sleep(delay)
    
    def send_bulk_emails(self, recipients_file: str, html_body: str = None, 
                         text_body: str = None, attachments: List[str] = None, 
                         dry_run: bool = None, skip_sent: bool = True) -> Dict:
        """Send bulk emails to recipients from file"""
        if attachments is None:
            attachments = []
            
        # Override dry_run if provided
        if dry_run is not None:
            self.config.dry_run = dry_run
            
        # Load recipients
        recipients = self._load_recipients(recipients_file)
        if not recipients:
            logger.error("No recipients loaded")
            return {"success": 0, "failed": 0, "skipped": 0, "rate_limited": 0}
            
        # Validate recipients
        valid_recipients = []
        for recipient in recipients:
            email = recipient.get('email', '')
            if not email or not self._validate_email(email):
                logger.warning(f"Invalid email address: {email}")
                continue
                
            # Skip if already sent (if requested)
            if skip_sent and self._check_if_sent(email):
                logger.info(f"Skipping already sent email to: {email}")
                continue
                
            valid_recipients.append(recipient)
            
        if not valid_recipients:
            logger.error("No valid recipients to send to")
            return {"success": 0, "failed": 0, "skipped": 0, "rate_limited": 0}
            
        # Count for confirmation prompt
        total_recipients = len(valid_recipients)
        
        # Confirmation prompt for large sends
        if total_recipients > 100 and not self.config.dry_run:
            if INTERACTIVE_AVAILABLE:
                confirm = questionary.confirm(
                    f"You are about to send {total_recipients} emails. Continue?",
                    default=False
                ).ask()
                if not confirm:
                    logger.info("Send operation cancelled by user")
                    return {"success": 0, "failed": 0, "skipped": 0, "rate_limited": 0}
            else:
                response = input(f"You are about to send {total_recipients} emails. Continue? (y/n): ")
                if response.lower() != 'y':
                    logger.info("Send operation cancelled by user")
                    return {"success": 0, "failed": 0, "skipped": 0, "rate_limited": 0}
        
        # Initialize counters
        success_count = 0
        failed_count = 0
        skipped_count = 0
        rate_limited_count = 0
        
        # Validate at least one SMTP server is reachable before starting
        if not self.config.dry_run:
            if not self._get_available_server():
                logger.error("No available SMTP servers")
                return {"success": 0, "failed": 0, "skipped": 0, "rate_limited": 0}
            
        try:
            # Send emails in batches
            for i, recipient in enumerate(valid_recipients):
                recipient_email = recipient.get('email', '')
                
                # Get subject from configuration
                subject = self.config.subject_config.get_subject(recipient)
                
                # Create message
                msg = self._create_message(
                    recipient, subject, html_body, text_body, attachments
                )
                
                # Send email (or simulate for dry run)
                if self.config.dry_run:
                    logger.info(f"[DRY RUN] Would send email to: {recipient_email} with subject: {subject}")
                    success_count += 1
                else:
                    # Send with retry logic
                    success, message, smtp_server = self._send_email(msg, recipient_email)
                    
                    if success:
                        logger.info(f"Successfully sent email to: {recipient_email} with subject: {subject}")
                        self._log_sent_email(recipient_email, "success", msg.get('Message-ID'), None, smtp_server, subject)
                        success_count += 1
                    else:
                        logger.error(f"Failed to send email to {recipient_email}: {message}")
                        self._log_sent_email(recipient_email, "failed", None, message, smtp_server, subject)
                        
                        # Check if this was a rate limiting issue
                        if "rate limited" in message.lower():
                            rate_limited_count += 1
                        else:
                            failed_count += 1
                
                # Throttle sending
                if not self.config.dry_run and i < len(valid_recipients) - 1:
                    self._throttle_send()
                    
        finally:
            # Disconnect all SMTP servers
            if not self.config.dry_run:
                for server in self.smtp_servers:
                    server.disconnect()
                
        # Generate summary
        summary = {
            "success": success_count,
            "failed": failed_count,
            "skipped": skipped_count,
            "rate_limited": rate_limited_count
        }
        
        logger.info(f"Email sending complete. Success: {success_count}, Failed: {failed_count}, "
                   f"Skipped: {skipped_count}, Rate Limited: {rate_limited_count}")
        
        # Export summary to CSV
        self._export_summary_to_csv(summary)
        
        return summary
    
    def _export_summary_to_csv(self, summary: Dict):
        """Export sending summary to CSV file"""
        timestamp = datetime.now().strftime("%Y%m%d")
        filename = f"uhuru_sent_{timestamp}.csv"
        
        try:
            # Get detailed logs from database
            conn = sqlite3.connect(self.sent_log_db)
            cursor = conn.cursor()
            
            # Get today's logs
            today = datetime.now().strftime("%Y-%m-%d")
            cursor.execute(
                "SELECT timestamp, recipient, status, message_id, error_message, smtp_server, subject FROM sent_log WHERE DATE(timestamp) = ?",
                (today,)
            )
            
            logs = cursor.fetchall()
            conn.close()
            
            # Write to CSV
            with open(filename, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["Timestamp", "Recipient", "Status", "Message-ID", "Error Message", "SMTP Server", "Subject"])
                
                for log in logs:
                    timestamp, recipient, status, message_id, error_message, smtp_server, subject = log
                    writer.writerow([timestamp, recipient, status, message_id, error_message, smtp_server, subject])
                    
            logger.info(f"Sent log exported to {filename}")
        except Exception as e:
            logger.error(f"Error exporting summary to CSV: {e}")


def main():
    """Main function to handle command line interface"""
    parser = argparse.ArgumentParser(description="Uhuru Mailer 2026 - Advanced Bulk Email System")
    parser.add_argument("--config", help="Configuration file path")
    parser.add_argument("--config-string", help="Configuration string")
    parser.add_argument("--letter", help="Letter file path (HTML or text)")
    parser.add_argument("--recipients", default=None, help="Recipients file (CSV or JSON)")
    parser.add_argument("--attachments", nargs="*", help="Attachment file paths")
    parser.add_argument("--dry-run", action="store_true", help="Validate recipients and attachments without sending")
    parser.add_argument("--skip-sent", dest="skip_sent", action="store_true", default=True, help="Skip recipients who have already received emails (default)")
    parser.add_argument("--no-skip-sent", dest="skip_sent", action="store_false", help="Re-send to recipients who have already received emails")
    parser.add_argument("--generate-dkim-keys", metavar="DOMAIN",
                        help="Generate a DKIM key pair for DOMAIN, print DNS records, then exit")

    args = parser.parse_args()

    # Key generation mode — no config or recipients needed
    if args.generate_dkim_keys:
        UhuruMailer2026.generate_dkim_keys(args.generate_dkim_keys)
        sys.exit(0)

    if not args.recipients:
        parser.error("--recipients is required")
    
    # Get configuration
    if args.config_string:
        mailer = UhuruMailer2026(config_string=args.config_string)
    elif args.config:
        mailer = UhuruMailer2026(config_file=args.config)
    else:
        # Look for default config file
        default_config = "uhuru_config.ini"
        if os.path.exists(default_config):
            mailer = UhuruMailer2026(config_file=default_config)
        else:
            logger.error("No configuration provided. Use --config, --config-string, or create uhuru_config.ini")
            sys.exit(1)
    
    # Get letter content
    html_body = ""
    text_body = ""
    
    if args.letter:
        try:
            with open(args.letter, 'r', encoding='utf-8') as f:
                content = f.read()
                
            # Determine if it's HTML or plain text
            if bool(re.search(r'<html|<!doctype\s+html', content, re.IGNORECASE)):
                html_body = content
                # Create simple text fallback
                text_body = re.sub(r'<[^>]+>', '', content)
                text_body = re.sub(r'\s+', ' ', text_body).strip()
            else:
                text_body = content
        except Exception as e:
            logger.error(f"Error loading letter: {e}")
            sys.exit(1)
    else:
        # Interactive mode for letter content
        if INTERACTIVE_AVAILABLE:
            letter_type = questionary.select(
                "What type of letter do you want to use?",
                choices=[
                    "Load from file",
                    "Enter HTML letter",
                    "Enter plain text letter"
                ]
            ).ask()
            
            if letter_type == "Load from file":
                letter_file = questionary.text("Letter file path:").ask()
                if letter_file and os.path.exists(letter_file):
                    with open(letter_file, 'r', encoding='utf-8') as f:
                        content = f.read()
                        
                    # Determine if it's HTML or plain text
                    if bool(re.search(r'<html|<!doctype\s+html', content, re.IGNORECASE)):
                        html_body = content
                        # Create simple text fallback
                        text_body = re.sub(r'<[^>]+>', '', content)
                        text_body = re.sub(r'\s+', ' ', text_body).strip()
                    else:
                        text_body = content
                        
            elif letter_type == "Enter HTML letter":
                html_body = questionary.text("Enter HTML letter:").ask()
                # Create simple text fallback
                text_body = re.sub(r'<[^>]+>', '', html_body)
                text_body = re.sub(r'\s+', ' ', text_body).strip()
                
            else:  # plain text
                text_body = questionary.text("Enter plain text letter:").ask()
        else:
            # Fallback to standard input
            letter_file = input("Letter file path (or press Enter to type): ")
            if letter_file and os.path.exists(letter_file):
                with open(letter_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                    
                # Determine if it's HTML or plain text
                if bool(re.search(r'<html|<!doctype\s+html', content, re.IGNORECASE)):
                    html_body = content
                    # Create simple text fallback
                    text_body = re.sub(r'<[^>]+>', '', content)
                    text_body = re.sub(r'\s+', ' ', text_body).strip()
                else:
                    text_body = content
            else:
                use_html = input("Use HTML letter? (y/n): ").lower() == 'y'
                if use_html:
                    html_body = input("Enter HTML letter: ")
                    # Create simple text fallback
                    text_body = re.sub(r'<[^>]+>', '', html_body)
                    text_body = re.sub(r'\s+', ' ', text_body).strip()
                else:
                    text_body = input("Enter plain text letter: ")
    
    # Send emails
    mailer.send_bulk_emails(
        recipients_file=args.recipients,
        html_body=html_body,
        text_body=text_body,
        attachments=args.attachments or [],
        dry_run=args.dry_run,
        skip_sent=args.skip_sent
    )


if __name__ == "__main__":
    main()