"""
Shared application state — imported by background_tasks, routes_comments, and reconciler.
Initialized once at startup; handlers reinitialised via init_handlers().
"""
import threading
from database import Database
from notifications import NotificationHandler
from job_queue import JobQueue
import logging

log = logging.getLogger(__name__)

# Core objects
db = Database()
scheduler = None
facebook_handler = None
facebook_comments_handler = None
sheets_handler = None
instagram_handler = None
notifications = NotificationHandler()

# Reconciler wakeup signal — set() wakes the reconciler immediately
reconcile_event = threading.Event()

# Comment action queue — serialises all FB comment API calls (hide/unhide/delete)
comment_queue = JobQueue(db, queue_name='comments')

# Webhook batch queue
webhook_queue = []
webhook_queue_lock = threading.Lock()
first_queued_time = None


def init_handlers():
    """(Re-)initialise Facebook, Scheduler, Sheets, and Instagram handlers from config."""
    global scheduler, facebook_handler, facebook_comments_handler, sheets_handler, instagram_handler

    from config import load_config
    from facebook_handler import FacebookHandler
    from facebook_comments_handler import FacebookCommentsHandler
    from sheets_handler import SheetsHandler
    from scheduler import Scheduler

    config = load_config()

    if config.get('facebook_page_id') and config.get('facebook_access_token'):
        try:
            facebook_handler = FacebookHandler(
                config['facebook_page_id'],
                config['facebook_access_token']
            )
            facebook_comments_handler = FacebookCommentsHandler(
                access_token=config['facebook_access_token'],
                page_id=config['facebook_page_id']
            )
            scheduler = Scheduler(db, facebook_handler)
        except Exception as e:
            log.error(f"Failed to init Facebook: {e}")

    if config.get('google_sheet_id'):
        try:
            sheets_handler = SheetsHandler(
                config['google_sheet_id'],
                config.get('google_credentials_file', 'credentials.json')
            )
        except Exception as e:
            log.error(f"Failed to init Sheets: {e}")

    ig_keys = ('instagram_ig_account_id', 'cloudinary_cloud_name',
               'cloudinary_api_key', 'cloudinary_api_secret')
    missing = [k for k in ig_keys if not config.get(k)]
    has_fb_token = bool(config.get('facebook_access_token'))
    log.info(f"[extensions] Instagram init check:")
    log.debug(f"[extensions]   missing IG keys: {missing if missing else 'none'}")
    log.debug(f"[extensions]   facebook_access_token present: {has_fb_token}")
    if not missing and has_fb_token:
        try:
            from instagram_handler import InstagramHandler
            instagram_handler = InstagramHandler(
                ig_business_account_id=config['instagram_ig_account_id'],
                access_token=config['facebook_access_token'],
                cloudinary_cloud_name=config['cloudinary_cloud_name'],
                cloudinary_api_key=config['cloudinary_api_key'],
                cloudinary_api_secret=config['cloudinary_api_secret'],
            )
            log.info("✅ Instagram handler initialized")
        except Exception as e:
            log.error(f"[extensions] ❌ Failed to init Instagram: {e}")
            log.error("traceback", exc_info=True)
    else:
        log.warning(f"[extensions] ⚠️  Instagram handler NOT initialized (missing keys or token)")
