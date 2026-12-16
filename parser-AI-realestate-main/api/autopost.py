import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from realestate_agent.models import GroupCandidate  # noqa: E402
from realestate_agent.publishing import MetaPublisher, PublishError, TelegramPublisher  # noqa: E402


class handler(BaseHTTPRequestHandler):
    """Vercel Python serverless endpoint for multi-platform auto-posting."""

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": "Некорректный JSON."})
            return

        platforms = data.get("platforms") or []
        text = (data.get("text") or "").strip()
        approved = bool(data.get("approved", False))
        chat_id = (data.get("chat_id") or "").strip()
        image_url = (data.get("image_url") or "").strip()
        raw_image_urls = data.get("image_urls") or []
        image_urls = [str(u).strip() for u in raw_image_urls if str(u).strip()] if isinstance(raw_image_urls, list) else []
        link = (data.get("link") or "").strip() or None

        if not platforms or not isinstance(platforms, list):
            self._send_json(400, {"ok": False, "error": "Укажите хотя бы одну платформу в platforms."})
            return
        if not text:
            self._send_json(400, {"ok": False, "error": "Текст объявления (text) не может быть пустым."})
            return

        results: dict[str, dict] = {}
        tg = TelegramPublisher()
        meta = MetaPublisher()

        for platform in platforms:
            key = str(platform).strip().lower()
            try:
                if key == "telegram":
                    candidate = GroupCandidate(
                        platform="telegram",
                        title=data.get("title") or "Telegram Channel",
                        url="",
                        country=data.get("country") or "",
                        allows_ads=True,
                        rules_checked=True,
                        chat_id=chat_id,
                    )
                    res = tg.publish(candidate, text, approved=approved)
                    results["telegram"] = {"ok": True, "result": res}
                elif key == "facebook":
                    res = meta.publish_facebook(
                        text,
                        link=link,
                        image_url=image_url or None,
                        image_urls=image_urls,
                        approved=approved,
                    )
                    results["facebook"] = {"ok": True, "result": res}
                elif key == "instagram":
                    res = meta.publish_instagram(text, image_url=image_url, approved=approved)
                    results["instagram"] = {"ok": True, "result": res}
                else:
                    results[key] = {"ok": False, "error": f"Неизвестная платформа: {platform}"}
            except PublishError as exc:
                results[key] = {"ok": False, "error": str(exc)}

        all_ok = all(item.get("ok") for item in results.values())
        self._send_json(200 if all_ok else 207, {"ok": all_ok, "results": results})
