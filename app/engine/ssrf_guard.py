"""SSRF Guard cho REST API Connector và Outbound Webhook (Task 121 Bước 2, Spec 09 §5.2).

Chính sách phân giải & kiểm soát địa chỉ mạng trước khi mở kết nối HTTP(S):
- Chỉ cho phép scheme ``http`` và ``https``; chặn tuyệt đối ``file://``, ``ftp://``, ``gopher://``, ...
- Luôn chặn ở mọi chế độ (kể cả khi ``allow_private_net=True`` và ``allow_loopback_for_test=True``):
  * Link-local & Cloud Metadata: ``169.254.0.0/16`` (AWS/GCP/Azure ``169.254.169.254``),
    ``fe80::/10``, ``fd00:ec2::/32`` (AWS IPv6 IMDS), ``100.100.100.200/32`` (Alibaba IMDS).
  * Địa chỉ không xác định / mạng hiện tại: ``0.0.0.0/8``, ``::``.
  * Multicast, broadcast, reserved (``224.0.0.0/4``, ``240.0.0.0/4``, ``ff00::/8``).
- Địa chỉ nội bộ LAN/VPN (RFC1918 ``10.0.0.0/8``, ``172.16.0.0/12``, ``192.168.0.0/16``,
  CGNAT/VPN ``100.64.0.0/10`` trừ metadata, IPv6 ULA ``fc00::/7`` trừ IMDS):
  * Mặc định chặn (``allow_private_net=False``).
  * Cho phép khi ``allow_private_net=True`` (cờ ``ALLOW_PRIVATE_NET = 'Y'`` do ADMIN bật).
- Địa chỉ Loopback (``127.0.0.0/8``, ``::1``, ``localhost``, ``*.localhost``):
  * Mặc định chặn.
  * CHỈ cho phép khi ``allow_loopback_for_test=True`` (phục vụ mock server kiểm thử nội bộ mà không
    mở dải RFC1918) HOẶC khi ``allow_private_net=True`` (do ADMIN chủ động bật cho môi trường nội bộ).
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from http.client import HTTPMessage
from typing import IO

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
ResolverFn = Callable[[str, int | None], Sequence[str]]

_ALLOWED_SCHEMES = frozenset({"http", "https"})

# Dải luôn bị chặn bất kể cờ cấu hình
_IPV4_THIS_NET = ipaddress.IPv4Network("0.0.0.0/8")
_IPV4_ALIBABA_IMDS = ipaddress.IPv4Network("100.100.100.200/32")
_IPV6_AWS_IMDS = ipaddress.IPv6Network("fd00:ec2::/32")
_IPV6_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")

# Dải mạng nội bộ LAN / VPN được phép khi allow_private_net=True
_PRIVATE_IPV4_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),
)
_PRIVATE_IPV6_ULA = ipaddress.IPv6Network("fc00::/7")


class SSRFViolationError(ValueError):
    """Ngoại lệ khi URL hoặc IP đích vi phạm chính sách chống SSRF."""


SSRFError = SSRFViolationError


def _unwrap_embedded_ipv4(ip: IPAddress) -> IPAddress:
    """Bóc tách IPv4 nhúng trong IPv6 (::ffff:x.x.x.x, 6to4, Teredo, NAT64) để chống lách kiểm tra."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip.sixtofour is not None:
            return ip.sixtofour
        if ip.teredo is not None:
            return ip.teredo[1]
        if ip in _IPV6_NAT64:
            return ipaddress.IPv4Address(ip.packed[-4:])
    return ip


def validate_ip_address(
    ip: str | IPAddress,
    *,
    allow_private_net: bool = False,
    allow_loopback_for_test: bool = False,
) -> IPAddress:
    """Kiểm tra một địa chỉ IP theo chính sách chống SSRF.

    - Luôn chặn link-local / cloud metadata (169.254.0.0/16, fe80::/10, fd00:ec2::/32,
      100.100.100.200), 0.0.0.0/8, multicast, reserved và zone-index (%eth0).
    - Loopback (127.0.0.0/8, ::1) chỉ được phép khi ``allow_loopback_for_test=True``
      hoặc ``allow_private_net=True``.
    - Mạng riêng LAN/VPN (RFC1918, CGNAT, IPv6 ULA) chỉ được phép khi ``allow_private_net=True``.
    """
    if isinstance(ip, str):
        raw = ip.strip()
        if not raw or "%" in raw:
            raise SSRFViolationError(f"Địa chỉ IP không hợp lệ hoặc chứa zone index: {ip!r}")
        try:
            parsed_ip: IPAddress = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise SSRFViolationError(f"Địa chỉ IP không hợp lệ: {ip!r}") from exc
    else:
        parsed_ip = ip

    effective_ip = _unwrap_embedded_ipv4(parsed_ip)

    # 1. Luôn chặn tuyệt đối (metadata, link-local, unspecified, multicast)
    if effective_ip.is_link_local:
        raise SSRFViolationError(f"Chặn địa chỉ link-local / metadata: {parsed_ip}")
    if effective_ip.is_unspecified:
        raise SSRFViolationError(f"Chặn địa chỉ không xác định: {parsed_ip}")
    if effective_ip.is_multicast:
        raise SSRFViolationError(f"Chặn địa chỉ multicast: {parsed_ip}")

    if isinstance(effective_ip, ipaddress.IPv4Address):
        if effective_ip in _IPV4_THIS_NET:
            raise SSRFViolationError(f"Chặn dải địa chỉ 0.0.0.0/8: {parsed_ip}")
        if effective_ip in _IPV4_ALIBABA_IMDS:
            raise SSRFViolationError(f"Chặn địa chỉ cloud metadata: {parsed_ip}")
    else:
        if effective_ip in _IPV6_AWS_IMDS:
            raise SSRFViolationError(f"Chặn địa chỉ cloud metadata IPv6: {parsed_ip}")

    # 2. Loopback (127.0.0.0/8, ::1 — kiểm tra trước is_reserved vì IPv6 ::1 thuộc ::/8)
    if effective_ip.is_loopback:
        if allow_loopback_for_test or allow_private_net:
            return effective_ip
        raise SSRFViolationError(f"Chặn địa chỉ loopback nội bộ: {parsed_ip}")

    # 3. Private LAN / VPN (RFC1918, RFC6598 CGNAT, RFC4193 IPv6 ULA)
    is_lan_or_vpn = (
        isinstance(effective_ip, ipaddress.IPv4Address) and any(effective_ip in net for net in _PRIVATE_IPV4_NETWORKS)
    ) or (isinstance(effective_ip, ipaddress.IPv6Address) and effective_ip in _PRIVATE_IPV6_ULA)
    if is_lan_or_vpn:
        if allow_private_net:
            return effective_ip
        raise SSRFViolationError(f"Chặn địa chỉ mạng nội bộ (RFC1918/VPN): {parsed_ip}")

    # 4. Các dải reserved / phi-global còn lại (240.0.0.0/4, TEST-NET 192.0.2.0/24, ...)
    if effective_ip.is_reserved or not effective_ip.is_global:
        raise SSRFViolationError(f"Chặn địa chỉ không thuộc không gian định tuyến công cộng: {parsed_ip}")

    return effective_ip


def _default_resolver(host: str, port: int | None) -> list[str]:
    """Phân giải DNS qua socket.getaddrinfo và trả danh sách chuỗi IP."""
    try:
        infos = socket.getaddrinfo(host, port or 80, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise SSRFViolationError(f"Không thể phân giải tên miền {host!r}: {exc}") from exc

    resolved: list[str] = []
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        ip_str = str(sockaddr[0])
        # Loại bỏ hậu tố %scope_id nếu hệ điều hành gắn kèm trên IPv6
        if "%" in ip_str:
            raise SSRFViolationError(f"Chặn địa chỉ IPv6 gắn scope nội bộ từ DNS: {ip_str}")
        if ip_str not in resolved:
            resolved.append(ip_str)
    return resolved


def _is_localhost_name(host: str) -> bool:
    lowered = host.rstrip(".").lower()
    return lowered in {"localhost", "localhost.localdomain"} or lowered.endswith(".localhost")


def _try_parse_ip_literal(host: str) -> IPAddress | None:
    if "%" in host:
        raise SSRFViolationError(f"Chặn IPv6 chứa zone index trong URL: {host!r}")
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def validate_url(
    url: str,
    *,
    allow_private_net: bool = False,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
) -> list[str]:
    """Kiểm tra tính an toàn chống SSRF của URL và trả danh sách địa chỉ IP đích đã xác thực.

    Ném ``SSRFViolationError`` nếu scheme khác http/https, hostname rỗng/lỗi, hoặc bất kỳ
    IP phân giải được nào bị cấm theo chính sách.
    """
    if not isinstance(url, str):
        raise SSRFViolationError("URL phải là chuỗi ký tự")

    clean_url = url.strip()
    if not clean_url or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_url):
        raise SSRFViolationError("URL rỗng hoặc chứa ký tự điều khiển không hợp lệ")

    try:
        parsed = urllib.parse.urlsplit(clean_url)
    except ValueError as exc:
        raise SSRFViolationError(f"Cú pháp URL không hợp lệ: {exc}") from exc

    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SSRFViolationError(f"Chỉ cho phép giao thức http/https (nhận: {scheme or 'rỗng'!r})")

    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFViolationError(f"Cổng kết nối trong URL không hợp lệ: {exc}") from exc
    if port is not None and (port <= 0 or port > 65535):
        raise SSRFViolationError(f"Cổng kết nối ngoài phạm vi hợp lệ: {port}")

    if "\\" in clean_url or parsed.username is not None or parsed.password is not None:
        raise SSRFViolationError("URL không được chứa thông tin xác thực nhúng hoặc dấu gạch chéo ngược")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFViolationError("URL thiếu tên miền hoặc địa chỉ máy chủ đích")

    if _is_localhost_name(hostname) and not (allow_loopback_for_test or allow_private_net):
        raise SSRFViolationError(f"Chặn truy cập máy chủ localhost: {hostname!r}")

    ip_literal = _try_parse_ip_literal(hostname)
    if ip_literal is not None:
        validated = validate_ip_address(
            ip_literal,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
        )
        return [str(validated)]

    resolve_fn = resolver if resolver is not None else _default_resolver
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    raw_ips = list(resolve_fn(hostname, effective_port))
    if not raw_ips:
        raise SSRFViolationError(f"Tên miền {hostname!r} không phân giải ra địa chỉ IP nào")

    validated_ips: list[str] = []
    for raw_ip in raw_ips:
        checked = validate_ip_address(
            raw_ip,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
        )
        ip_text = str(checked)
        if ip_text not in validated_ips:
            validated_ips.append(ip_text)

    return validated_ips


def is_url_safe(
    url: str,
    *,
    allow_private_net: bool = False,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
) -> tuple[bool, str | None]:
    """Kiểm tra nhanh URL không ném ngoại lệ: trả về ``(True, None)`` hoặc ``(False, lý_do)``."""
    try:
        validate_url(
            url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
        return True, None
    except SSRFViolationError as exc:
        return False, str(exc)


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Bộ xử lý HTTP Redirect kiểm tra lại chống SSRF trên mọi đích chuyển hướng (301/302/303/307/308)."""

    def __init__(
        self,
        *,
        allow_private_net: bool = False,
        allow_loopback_for_test: bool = False,
        resolver: ResolverFn | None = None,
    ) -> None:
        super().__init__()
        self._allow_private_net = allow_private_net
        self._allow_loopback_for_test = allow_loopback_for_test
        self._resolver = resolver

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved_target = urllib.parse.urljoin(req.full_url, newurl)
        validate_url(
            resolved_target,
            allow_private_net=self._allow_private_net,
            allow_loopback_for_test=self._allow_loopback_for_test,
            resolver=self._resolver,
        )
        old_sp = urllib.parse.urlsplit(req.full_url)
        new_sp = urllib.parse.urlsplit(resolved_target)
        same_origin = (old_sp.scheme.lower(), old_sp.netloc.lower()) == (new_sp.scheme.lower(), new_sp.netloc.lower())

        # Hỗ trợ 307/308 giữ nguyên phương thức POST và payload trên cùng origin (tương đương curl --location)
        if code in (307, 308) and req.get_method().upper() == "POST" and same_origin:
            new_headers = {k: v for k, v in req.header_items() if k.lower() not in ("host", "content-length")}
            return urllib.request.Request(
                resolved_target,
                data=req.data,
                headers=new_headers,
                origin_req_host=req.origin_req_host,
                unverifiable=True,
                method="POST",
            )

        redirected = super().redirect_request(req, fp, code, msg, headers, resolved_target)
        if redirected is not None and not same_origin:
            # Không rò rỉ thông tin xác thực sang máy chủ khác origin khi chuyển hướng
            for sensitive_hdr in ("Authorization", "authorization", "Cookie", "cookie", "X-Api-Key", "x-api-key"):
                if redirected.has_header(sensitive_hdr):
                    redirected.remove_header(sensitive_hdr)
        return redirected
