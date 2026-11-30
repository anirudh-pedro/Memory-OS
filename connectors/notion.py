import os
import sys
from datetime import datetime, timezone
from composio import Composio
from models.memory import RepositoryDocument
from storage.db import insert_repository_document, get_connection


def _parse_utc_iso(ts_str: str) -> datetime | None:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    if not ts_str or not isinstance(ts_str, str):
        return None
    try:
        cleaned = ts_str.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None

def get_page_title(page: dict) -> str:
    properties = page.get("properties", {}) or {}
    # Title is usually in 'title' field or 'Name' field
    title_text = ""
    for field_name in ["title", "Name", "name"]:
        prop = properties.get(field_name)
        if isinstance(prop, dict):
            title_list = prop.get("title") or prop.get("rich_text") or []
            if isinstance(title_list, list) and title_list:
                title_text = "".join([t.get("plain_text", "") for t in title_list if isinstance(t, dict)])
                if title_text:
                    break
    if not title_text:
        title_text = f"Notion Page {page.get('id')}"
    return title_text

import os

def sync_notion():
    try:
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass

        print("Syncing Notion...\n")
        c = Composio()
        user_id = os.getenv("COMPOSIO_USER_ID", "user_123")
        s = c.create(user_id=user_id)

        # Verify Notion toolkit is active
        toolkits_info = s.toolkits()
        notion_tk = next((t for t in toolkits_info.items if t.slug == "notion"), None)
        if not notion_tk or not (notion_tk.connection and notion_tk.connection.is_active):
            print("Notion connection not active.")
            return

        # Fetch page list via Composio with cursor pagination
        pages = []
        next_cursor = None
        for _ in range(50):
            search_args = {"query": ""}
            if next_cursor:
                search_args["start_cursor"] = next_cursor
            resp = s.execute(tool_slug="notion_search_notion_page", arguments=search_args)
            if not resp or resp.error or not resp.data:
                break

            resp_data = resp.data
            if isinstance(resp_data, dict) and "response_data" in resp_data:
                resp_data = resp_data["response_data"]

            page_batch = resp_data.get("results") or []
            if not isinstance(page_batch, list) or not page_batch:
                break
            pages.extend(page_batch)

            has_more = bool(resp_data.get("has_more"))
            next_cursor = resp_data.get("next_cursor")
            if not has_more or not next_cursor:
                break

        if not pages:
            print("No Notion pages found.")
            return

        print(f"Found {len(pages)} Notion pages")

        conn = get_connection()
        try:
            cursor = conn.cursor()
            synced_count = 0
            skipped_count = 0

            for page in pages:
                if not isinstance(page, dict):
                    continue

                if page.get("archived") or page.get("in_trash"):
                    skipped_count += 1
                    continue

                page_id = page.get("id")
                if not page_id:
                    continue

                title = get_page_title(page)
                page_source = f"notion_page:{page_id}"
                last_edited_time = page.get("last_edited_time") or ""
                edited_dt = _parse_utc_iso(last_edited_time)

                # Incremental check keyed by unique page_id source first, then legacy title
                cursor.execute(
                    "SELECT file_name, synced_at FROM repository_documents WHERE repo_name = 'Notion' AND source = ?",
                    (page_source,)
                )
                row = cursor.fetchone()
                resolved_file_name = title
                if row:
                    resolved_file_name = row[0]
                    stored_synced_at = row[1]
                else:
                    # Check if another page already owns this title
                    cursor.execute(
                        "SELECT source, synced_at FROM repository_documents WHERE repo_name = 'Notion' AND file_name = ?",
                        (title,)
                    )
                    title_row = cursor.fetchone()
                    if title_row:
                        existing_src = title_row[0] or ""
                        if existing_src.startswith("notion_page:") and existing_src != page_source:
                            resolved_file_name = f"{title} ({str(page_id)[:8]})"
                            stored_synced_at = None
                        else:
                            stored_synced_at = title_row[1]
                    else:
                        stored_synced_at = None

                synced_dt = _parse_utc_iso(stored_synced_at) if stored_synced_at else None
                if synced_dt is not None and edited_dt is not None and synced_dt >= edited_dt:
                    skipped_count += 1
                    continue

                # Fetch page content
                try:
                    print(f"Syncing page: {resolved_file_name}")
                    resp_content = s.execute(
                        tool_slug="notion_get_page_markdown",
                        arguments={"page_id": page_id}
                    )
                    if resp_content and not resp_content.error and resp_content.data:
                        content_data = resp_content.data
                        if isinstance(content_data, dict) and "response_data" in content_data:
                            content_data = content_data["response_data"]

                        markdown = content_data.get("markdown") or ""
                        if markdown.strip():
                            doc = RepositoryDocument(
                                repo_name="Notion",
                                file_name=resolved_file_name,
                                content=markdown,
                                source=page_source,
                                synced_at=datetime.now(timezone.utc).isoformat()
                            )
                            insert_repository_document(doc)
                            synced_count += 1
                        else:
                            print(f"Page '{resolved_file_name}' content was empty.")
                    else:
                        print(f"Failed to fetch content for page: {resolved_file_name}")
                except Exception as e:
                    print(f"Error fetching page content for '{resolved_file_name}': {e}")
        finally:
            conn.close()
        print(f"Notion Sync Complete: {synced_count} pages synced, {skipped_count} pages skipped.")

    except Exception as e:
        print(f"Error during Notion sync: {e}")


from connectors.base import BaseConnector
from connectors.registry import register

@register
class NotionConnector(BaseConnector):
    name = "Notion"
    slug = "notion"

    def authenticate(self) -> bool:
        try:
            c = Composio()
            user_id = os.getenv("COMPOSIO_USER_ID", "user_123")
            s = c.create(user_id=user_id)
            toolkits_info = s.toolkits()
            tk = next((t for t in toolkits_info.items if t.slug == "notion"), None)
            return bool(tk and tk.connection and tk.connection.is_active)
        except Exception:
            return False

    def sync(self) -> dict:
        try:
            sync_notion()
            return {"status": "success"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def health(self) -> tuple[bool, str]:
        if self.authenticate():
            return True, "Connected"
        return False, "Not connected"

