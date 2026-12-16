import json
import os
import urllib.error
import urllib.request

from .compliance import check_ad_text
from .models import GroupCandidate


class PublishError(RuntimeError):
    pass


class TelegramPublisher:
    """Send one approved message via the official Telegram Bot API."""

    API = "https://api.telegram.org"

    def __init__(self, token: str | None = None, allowed_chat_ids: set[str] | None = None):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        configured = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
        self.allowed_chat_ids = allowed_chat_ids if allowed_chat_ids is not None else {
            item.strip() for item in configured.split(",") if item.strip()
        }

    def publish(self, candidate: GroupCandidate, text: str, *, approved: bool = False) -> dict:
        if not approved:
            raise PublishError("Публикация требует явного ручного подтверждения (approved=True).")
        if candidate.platform.casefold() != "telegram":
            raise PublishError("Поддерживается только Telegram Bot API.")
        if candidate.allows_ads is not True or not candidate.rules_checked:
            raise PublishError("Нужно подтвердить правила группы и разрешение рекламы.")
        if not candidate.chat_id or candidate.chat_id not in self.allowed_chat_ids:
            raise PublishError("chat_id отсутствует в TELEGRAM_ALLOWED_CHAT_IDS.")
        check = check_ad_text(text)
        if not check.ok:
            raise PublishError("Проверка объявления не пройдена: " + " ".join(check.issues))
        if not self.token:
            raise PublishError("Не задан TELEGRAM_BOT_TOKEN.")

        payload = json.dumps({"chat_id": candidate.chat_id, "text": text, "disable_web_page_preview": True}).encode()
        request = urllib.request.Request(
            f"{self.API}/bot{self.token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PublishError(f"Ошибка запроса к Telegram Bot API: {exc}") from exc
        if not result.get("ok"):
            raise PublishError(f"Telegram Bot API отклонил сообщение: {result.get('description', 'неизвестная ошибка')}")
        return result["result"]


class MetaPublisher:
    """Publish approved posts to Facebook Pages and Instagram Business accounts via Meta Graph API."""

    GRAPH_API = "https://graph.facebook.com/v21.0"

    def __init__(
        self,
        page_access_token: str | None = None,
        fb_page_id: str | None = None,
        ig_user_id: str | None = None,
    ):
        self.page_access_token = page_access_token or os.environ.get("META_PAGE_ACCESS_TOKEN", "")
        self.fb_page_id = fb_page_id or os.environ.get("META_FB_PAGE_ID", "")
        self.ig_user_id = ig_user_id or os.environ.get("META_IG_USER_ID", "")

    def _post_json(self, endpoint: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.GRAPH_API}/{endpoint.lstrip('/')}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise PublishError(f"Meta Graph API ошибка ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PublishError(f"Ошибка запроса к Meta Graph API: {exc}") from exc

    def publish_facebook(
        self,
        text: str,
        *,
        link: str | None = None,
        image_url: str | None = None,
        image_urls: list[str] | None = None,
        approved: bool = False,
    ) -> dict:
        if not approved:
            raise PublishError("Публикация требует явного ручного подтверждения (approved=True).")
        check = check_ad_text(text)
        if not check.ok:
            raise PublishError("Проверка объявления не пройдена: " + " ".join(check.issues))
        if not self.page_access_token or not self.fb_page_id:
            raise PublishError("Не заданы META_PAGE_ACCESS_TOKEN или META_FB_PAGE_ID.")
        photos = [u.strip() for u in (image_urls or []) if u and u.strip()]
        if image_url and image_url.strip() and image_url.strip() not in photos:
            photos.insert(0, image_url.strip())
        if len(photos) == 1:
            return self._post_json(
                f"{self.fb_page_id}/photos",
                {"url": photos[0], "caption": text, "access_token": self.page_access_token},
            )
        if len(photos) > 1:
            media_ids = []
            for url in photos:
                res = self._post_json(
                    f"{self.fb_page_id}/photos",
                    {"url": url, "published": False, "access_token": self.page_access_token},
                )
                if not res.get("id"):
                    raise PublishError("Meta Graph API не вернул id для загруженного фото.")
                media_ids.append({"media_fbid": res["id"]})
            payload: dict = {
                "message": text,
                "attached_media": media_ids,
                "access_token": self.page_access_token,
            }
            if link:
                payload["link"] = link
            return self._post_json(f"{self.fb_page_id}/feed", payload)
        payload = {"message": text, "access_token": self.page_access_token}
        if link:
            payload["link"] = link
        return self._post_json(f"{self.fb_page_id}/feed", payload)

    def publish_instagram(self, text: str, *, image_url: str, approved: bool = False) -> dict:
        if not approved:
            raise PublishError("Публикация требует явного ручного подтверждения (approved=True).")
        check = check_ad_text(text)
        if not check.ok:
            raise PublishError("Проверка объявления не пройдена: " + " ".join(check.issues))
        if not self.page_access_token or not self.ig_user_id:
            raise PublishError("Не заданы META_PAGE_ACCESS_TOKEN или META_IG_USER_ID.")
        if not image_url:
            raise PublishError("Для публикации в Instagram требуется image_url (публичная ссылка на изображение).")

        container = self._post_json(
            f"{self.ig_user_id}/media",
            {
                "image_url": image_url,
                "caption": text,
                "access_token": self.page_access_token,
            },
        )
        creation_id = container.get("id")
        if not creation_id:
            raise PublishError("Meta Graph API не вернул creation_id для Instagram медиа.")
        return self._post_json(
            f"{self.ig_user_id}/media_publish",
            {
                "creation_id": creation_id,
                "access_token": self.page_access_token,
            },
        )
