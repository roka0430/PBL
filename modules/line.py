import os
import urllib3

from linebot.v3.messaging import (
    ApiClient,
    Configuration,
    MessagingApi,
    PushMessageRequest,
    TextMessage,
)
from linebot.v3.messaging.exceptions import ApiException

PROXY = "http://po.cc.ibaraki-ct.ac.jp:3128"


class LineMessage:
    def __init__(self):
        channel_access_token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")
        self.user_id = os.environ.get("LINE_USER_ID", "")

        missing = []

        if not channel_access_token:
            missing.append("LINE_CHANNEL_ACCESS_TOKEN")

        if not self.user_id:
            missing.append("LINE_USER_ID")

        if missing:
            raise ValueError(
                "LINE送信に必要な設定が不足しています: " + ", ".join(missing)
            )

        self.configuration = Configuration(access_token=channel_access_token)

    def send(self, text):
        if not text or not text.strip():
            return False

        # TODO mockここから
        print("[LINE ここから]")
        print(text)
        print("[LINE ここまで]")
        return True
        # TODO ここまで

        try:
            with ApiClient(self.configuration) as api_client:
                api_client.rest_client.pool_manager = urllib3.ProxyManager(PROXY)
                api = MessagingApi(api_client)

                api.push_message(
                    PushMessageRequest(
                        to=self.user_id,
                        messages=[TextMessage(text=text)],
                    )
                )
        except ApiException as e:
            print(f"Failed to send line message: HTTP {e.status} {e.body}")
            return False

        return True
