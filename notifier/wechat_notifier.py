# 微信推送模块
from wechatpy import WeChatClient

class WeChatNotifier:
    def __init__(self, app_id, app_secret):
        self.client = WeChatClient(app_id, app_secret)

    def send_notification(self, title, content):
        try:
            self.client.message.send_text(
                user_id="@all",
                content=f"标题: {title}\n内容: {content}"
            )
            print("微信推送成功！")
        except Exception as e:
            print(f"微信推送失败: {e}")