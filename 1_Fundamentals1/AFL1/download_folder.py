"""download_folder — Google Drive folder downloader (module)

Drop-in module extracted from the notebook `download_folder.ipynb`.

Main public function:
- run_interactive_workflow(): interactive prompt to choose and download a folder from a Drive/folder/shared-drive URL

Other helpers are exported so this module can be used programmatically.

Example:
    from download_folder import run_interactive_workflow
    run_interactive_workflow()

Notes:
- Expects `credentials.json` (OAuth client ID) in working directory for interactive OAuth
  or `service-account.json` for service-account usage.
- Installs required Google API packages automatically if missing (convenience behavior
  copied from the original notebook).
"""
from __future__ import annotations

import os
import re
import sys
import io
import time
import tempfile
import mimetypes
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# --- ensure runtime dependencies (convenience, mirrors notebook behavior) ---
def _ensure_packages() -> None:
    try:
        import googleapiclient  # noqa: F401
    except Exception:
        subprocess.check_call([
            sys.executable, "-m", "pip", "install", "--upgrade",
            "google-api-python-client", "google-auth-httplib2", "google-auth-oauthlib", "pandas"
        ])

_ensure_packages()

from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

# allow reading file contents as well as metadata (needed for downloads)
SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
]

# mapping for Google-native files -> preferred export mime + extension
_EXPORT_MAP = {
    'application/vnd.google-apps.document': ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'),
    'application/vnd.google-apps.spreadsheet': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.xlsx'),
    'application/vnd.google-apps.presentation': ('application/vnd.openxmlformats-officedocument.presentationml.presentation', '.pptx'),
    'application/vnd.google-apps.drawing': ('image/png', '.png'),
}

# --- authentication helpers ---

def get_drive_service(creds_json: str = 'credentials.json', token_file: str = 'token.json', scopes: Optional[List[str]] = None):
    """Interactive OAuth2.0 flow (Desktop) — saves token to `token_file`.

    - Put your `credentials.json` (OAuth client ID) in the working directory.
    - First run will open a browser for consent.
    """
    if scopes is None:
        scopes = SCOPES

    creds = None
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, scopes)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(creds_json):
                raise FileNotFoundError(
                    "credentials.json not found — create OAuth client ID in Google Cloud Console and save as credentials.json"
                )
            flow = InstalledAppFlow.from_client_secrets_file(creds_json, scopes)
            creds = flow.run_local_server(port=0)
        with open(token_file, 'w') as f:
            f.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)


def get_drive_service_service_account(sa_file: str = 'service-account.json', scopes: Optional[List[str]] = None):
    """Service-account auth. Service account must be granted access to the Drive/folder.

    Note: service accounts cannot see user My Drive without domain-wide delegation; share folders with the service account email instead.
    """
    if scopes is None:
        scopes = SCOPES
    if not os.path.exists(sa_file):
        raise FileNotFoundError(f"Service account file not found: {sa_file}")
    creds = service_account.Credentials.from_service_account_file(sa_file, scopes=scopes)
    return build('drive', 'v3', credentials=creds)


# --- URL / ID parsing and listing ---

def extract_id_type(url_or_id: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Return (id, type) where type in {'folder','file','drive','unknown'}.
    Accepts full URL or raw id.
    """
    if not url_or_id:
        return None, None
    s = str(url_or_id)
    patterns = [
        (r'drive.google.com/(?:drive/u/\d+/)?folders/([a-zA-Z0-9_-]+)', 'folder'),
        (r'drive.google.com/file/d/([a-zA-Z0-9_-]+)', 'file'),
        (r'drive.google.com/open\?id=([a-zA-Z0-9_-]+)', 'file'),
        (r'drive.google.com/drive/(?:u/\d+/)?shared-drives/([a-zA-Z0-9_-]+)', 'drive'),
        (r'docs.google.com/drive/folders/([a-zA-Z0-9_-]+)', 'folder'),
    ]
    for pat, typ in patterns:
        m = re.search(pat, s)
        if m:
            return m.group(1), typ
    # fallback: if input *looks like* an id (length >=10) treat as unknown id
    m = re.search(r'([a-zA-Z0-9_-]{10,})', s)
    if m:
        return m.group(1), 'unknown'
    return None, None


def list_drive_contents(service, url_or_id: str, page_size: int = 200) -> List[Dict[str, Any]]:
    """List files for a folder ID/URL or all files in a shared-drive.

    Returns: list of file dicts (id, name, mimeType, webViewLink, ...)
    """
    file_id, id_type = (extract_id_type(url_or_id) if isinstance(url_or_id, str) else (url_or_id, 'unknown'))
    if not file_id:
        raise ValueError('Could not extract a Drive/folder/drive ID from the provided URL or ID.')

    results: List[Dict[str, Any]] = []

    # If URL pointed to a shared drive
    if id_type == 'drive' or ('shared-drives' in str(url_or_id)):
        page_token = None
        while True:
            resp = service.files().list(
                corpora='drive',
                driveId=file_id,
                includeItemsFromAllDrives=True,
                supportsAllDrives=True,
                pageSize=page_size,
                fields='nextPageToken, files(id, name, mimeType, webViewLink)'
            ).execute()
            results.extend(resp.get('files', []))
            page_token = resp.get('nextPageToken')
            if not page_token:
                break
        return results

    # Otherwise get metadata to decide whether it's a folder or single file
    meta = service.files().get(fileId=file_id, fields='id, name, mimeType').execute()
    if meta.get('mimeType') == 'application/vnd.google-apps.folder' or id_type == 'folder':
        q = f"'{file_id}' in parents and trashed = false"
        page_token = None
        while True:
            resp = service.files().list(
                q=q,
                pageSize=page_size,
                fields='nextPageToken, files(id, name, mimeType, webViewLink)',
                includeItemsFromAllDrives=True,
                supportsAllDrives=True,
                pageToken=page_token
            ).execute()
            results.extend(resp.get('files', []))
            page_token = resp.get('nextPageToken')
            if not page_token:
                break
        return results

    # single file
    return [meta]


# --- file / folder download helpers ---

def sanitize_filename(name: str) -> str:
    """Make a filesystem-safe filename (basic)."""
    name = (name or '').strip()
    return re.sub(r'[<>:\\"/\\|?*\x00-\x1F]', '_', name)


def _ensure_unique_dir(path: str) -> str:
    p = Path(path)
    if not p.exists():
        p.mkdir(parents=True, exist_ok=True)
        return str(p)
    i = 1
    while True:
        candidate = Path(f"{str(p)}_{i}")
        if not candidate.exists():
            candidate.mkdir(parents=True, exist_ok=True)
            return str(candidate)
        i += 1


def _unique_file_path(dest_dir: str, filename: str) -> str:
    p = Path(dest_dir) / filename
    if not p.exists():
        return str(p)
    stem = p.stem
    suffix = p.suffix
    i = 1
    while True:
        candidate = Path(dest_dir) / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return str(candidate)
        i += 1


def download_file(service, file_meta: Dict[str, Any], dest_dir: str) -> Optional[str]:
    """Download a single file (handles Google-native types via export)."""
    file_id = file_meta['id']
    name = sanitize_filename(file_meta.get('name', file_id))
    mime = file_meta.get('mimeType', '')
    Path(dest_dir).mkdir(parents=True, exist_ok=True)

    final_path = None
    tmp_path = None
    try:
        if mime.startswith('application/vnd.google-apps'):
            export_mime, ext = _EXPORT_MAP.get(mime, ('application/pdf', '.pdf'))
            target_name = name if name.lower().endswith(ext) else name + ext
            final_path = _unique_file_path(dest_dir, target_name)
            request = service.files().export_media(fileId=file_id, mimeType=export_mime)
        else:
            ext = Path(name).suffix or mimetypes.guess_extension(mime) or ''
            target_name = name if Path(name).suffix else name + ext
            final_path = _unique_file_path(dest_dir, target_name)
            request = service.files().get_media(fileId=file_id, supportsAllDrives=True)

        fd, tmp_path = tempfile.mkstemp(prefix=target_name + '.', suffix='.part', dir=dest_dir)
        os.close(fd)
        with open(tmp_path, 'wb') as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                status, done = downloader.next_chunk()
                if status:
                    print(f"Downloading {os.path.basename(final_path)} — {int(status.progress() * 100)}%")
        os.replace(tmp_path, final_path)
        print(f"Saved: {final_path}")
        return final_path
    except Exception as e:
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        print(f"ERROR downloading {name} ({file_id}): {e}")
        return None


def download_folder_recursive(service, folder_id: str, dest_dir: str) -> str:
    """Recursively download a Drive folder to local `dest_dir`.

    - preserves folder structure
    - auto-creates `dest_dir` (appends suffix if it already exists)
    """
    dest_dir = _ensure_unique_dir(dest_dir)
    print(f"Downloading folder -> {dest_dir}")

    page_token = None
    q = f"'{folder_id}' in parents and trashed = false"
    while True:
        resp = service.files().list(
            q=q,
            pageSize=1000,
            fields='nextPageToken, files(id, name, mimeType)',
            includeItemsFromAllDrives=True,
            supportsAllDrives=True,
            pageToken=page_token
        ).execute()
        for f in resp.get('files', []):
            if f.get('mimeType') == 'application/vnd.google-apps.folder':
                subdir = os.path.join(dest_dir, sanitize_filename(f['name']))
                download_folder_recursive(service, f['id'], subdir)
            else:
                download_file(service, f, dest_dir)
        page_token = resp.get('nextPageToken')
        if not page_token:
            break

    return dest_dir


# --- folder selection / interactive helpers ---

def list_subfolders(service, drive_url_or_id: str) -> List[Dict[str, Any]]:
    """Return a list of subfolder metadata under the provided Drive/folder URL or ID."""
    items = list_drive_contents(service, drive_url_or_id)
    folders = [it for it in items if it.get('mimeType') == 'application/vnd.google-apps.folder']
    return sorted(folders, key=lambda x: x.get('name', '').lower())


def choose_folder_and_download(service, drive_url_or_id: str, dest_root: Optional[str] = None) -> Optional[str]:
    """Interactive: show folders, prompt user to choose one, then download it recursively."""
    if dest_root is None:
        dest_root = os.getcwd()
    folders = list_subfolders(service, drive_url_or_id)
    if not folders:
        print('No subfolders found at that location.')
        return None
    print('\nFolders:')
    for i, f in enumerate(folders, start=1):
        print(f"{i}. {f['name']}  (id: {f['id']})")
    sel = input('\nEnter folder number or exact folder name to download: ').strip()

    chosen = None
    if sel.isdigit():
        idx = int(sel) - 1
        if 0 <= idx < len(folders):
            chosen = folders[idx]
    else:
        matches = [f for f in folders if f['name'].lower() == sel.lower()]
        if len(matches) == 1:
            chosen = matches[0]
        elif len(matches) > 1:
            print('Multiple exact-name matches found — choose by number:')
            for i, f in enumerate(matches, start=1):
                print(f"{i}. {f['name']}  (id: {f['id']})")
            idx2 = input('Enter index: ').strip()
            if idx2.isdigit():
                c = int(idx2) - 1
                if 0 <= c < len(matches):
                    chosen = matches[c]

    if not chosen:
        print('No valid folder selected; aborting.')
        return None

    dest_dir = os.path.join(dest_root, sanitize_filename(chosen['name']))
    download_folder_recursive(service, chosen['id'], dest_dir)
    return dest_dir


def download_folder_by_name(service, drive_url_or_id: str, folder_name: str, dest_root: Optional[str] = None) -> str:
    """Non-interactive: find first matching subfolder by name and download it."""
    if dest_root is None:
        dest_root = os.getcwd()
    folders = list_subfolders(service, drive_url_or_id)
    matches = [f for f in folders if f['name'].lower() == folder_name.lower()]
    if not matches:
        raise FileNotFoundError(f"Folder named '{folder_name}' not found under the provided URL")
    chosen = matches[0]
    dest_dir = os.path.join(dest_root, sanitize_filename(chosen['name']))
    download_folder_recursive(service, chosen['id'], dest_dir)
    return dest_dir


# --- convenience example / interactive workflow ---

def example_list(drive_url: str):
    """Run interactive auth and return the listing for the provided Drive/folder URL.

    Returns the raw list of items (and prints a small table if pandas is available).
    """
    svc = get_drive_service()
    items = list_drive_contents(svc, drive_url)
    if not items:
        print('No items found.')
        return items
    try:
        import pandas as _pd
        df = _pd.DataFrame(items)
        cols = [c for c in ['name', 'id', 'mimeType', 'webViewLink'] if c in df.columns]
        print(df[cols].fillna(''))
    except Exception:
        print(f"Found {len(items)} items (pandas not available for pretty display).")
    return items


def run_interactive_workflow() -> Optional[str]:
    """Prompt for a Drive/folder URL, list subfolders, then prompt which to download."""
    url = input('Enter Google Drive folder/shared-drive URL or raw ID (leave blank to cancel): ').strip()
    if not url:
        print('Cancelled.')
        return None

    svc = get_drive_service()

    # show top-level contents (helpful context)
    print('\nTop-level items (first 50):')
    items = list_drive_contents(svc, url, page_size=50)
    if not items:
        print('No items found at that location.')
        return None

    # show only folders for selection
    folders = [it for it in items if it.get('mimeType') == 'application/vnd.google-apps.folder']
    if not folders:
        print('\nNo subfolders found under the provided URL.\nIf you intended to download a single file, use `list_drive_contents` and `download_file` manually.')
        return None

    print('\nSubfolders:', flush=True)
    for i, f in enumerate(folders, start=1):
        print(f"{i}. {f['name']}  (id: {f['id']})", flush=True)
    sys.stdout.flush()

    sel = input('\nEnter folder number or exact folder name to download (or blank to cancel): ').strip()
    if not sel:
        print('Cancelled.')
        return None

    # resolve selection
    chosen = None
    if sel.isdigit():
        idx = int(sel) - 1
        if 0 <= idx < len(folders):
            chosen = folders[idx]
    else:
        matches = [f for f in folders if f['name'].lower() == sel.lower()]
        if len(matches) == 1:
            chosen = matches[0]
        elif len(matches) > 1:
            print('Multiple exact-name matches found — choose by number:')
            for i, f in enumerate(matches, start=1):
                print(f"{i}. {f['name']}  (id: {f['id']})")
            idx2 = input('Enter index: ').strip()
            if idx2.isdigit():
                c = int(idx2) - 1
                if 0 <= c < len(matches):
                    chosen = matches[c]

    if not chosen:
        print('No valid folder selected; aborting.')
        return None

    dest = download_folder_recursive(svc, chosen['id'], os.path.join(os.getcwd(), sanitize_filename(chosen['name'])))
    print('\nDone.')
    return dest


__all__ = [
    'get_drive_service', 'get_drive_service_service_account', 'list_drive_contents',
    'download_file', 'download_folder_recursive', 'list_subfolders', 'choose_folder_and_download',
    'download_folder_by_name', 'run_interactive_workflow', 'example_list', 'extract_id_type'
]


if __name__ == '__main__':
    run_interactive_workflow()
