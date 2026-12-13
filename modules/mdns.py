import socket
import threading

from zeroconf import Zeroconf, ServiceInfo

REFRESH_INTERVAL_SEC = 60


def get_local_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    finally:
        sock.close()


class _MdnsAdvertiser:
    def __init__(self, hostname, service_name, port, refresh_interval_sec):
        self._hostname = hostname
        self._service_name = service_name
        self._port = port
        self._refresh_interval_sec = refresh_interval_sec

        self._zeroconf = Zeroconf()
        self._ip = get_local_ip()
        self.info = self._make_info(self._ip)
        self._zeroconf.register_service(self.info)

        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._refresh_loop, daemon=True)
        self._thread.start()

    def _make_info(self, ip):
        return ServiceInfo(
            "_http._tcp.local.",
            self._service_name,
            addresses=[socket.inet_aton(ip)],
            port=self._port,
            server=self._hostname,
        )

    def _refresh_loop(self):
        while not self._stop_event.wait(self._refresh_interval_sec):
            try:
                ip = get_local_ip()
            except Exception:
                continue

            if ip != self._ip:
                print(f"[mDNS] IPアドレスが変わりました: {self._ip} -> {ip}")
                self._ip = ip
                self.info = self._make_info(ip)

            try:
                self._zeroconf.update_service(self.info)
            except Exception as e:
                print(f"[mDNS] 再アナウンスに失敗しました: {e}")

    def unregister_service(self, info=None):
        self._stop_event.set()
        self._zeroconf.unregister_service(self.info)

    def close(self):
        self._stop_event.set()
        self._zeroconf.close()


def start_mdns(hostname, service_name, port, refresh_interval_sec=REFRESH_INTERVAL_SEC):
    advertiser = _MdnsAdvertiser(hostname, service_name, port, refresh_interval_sec)

    print(f"[mDNS] \033[32mhttp://{hostname.rstrip('.')}:{port}\033[0m")

    return advertiser, advertiser.info
