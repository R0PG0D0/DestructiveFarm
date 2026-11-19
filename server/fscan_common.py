"""Pinned fscan port discovery protocol; no service/credential/exploit plugins."""
import hashlib
import ipaddress
import re
from pathlib import Path

VERSION = "1.8.4"
SHA256 = "e82ecbe3823046a27d8c39cc0a4acb498f415549946c9ff0e241838b34ed5a21"
BINARY = Path(__file__).resolve().parent / "bin/fscan-1.8.4"
PORTS = "21,22,80,81,135,139,443,445,1433,1521,3306,5432,6379,7001,8000,8080,8089,9000,9200,11211,27017"
ACTIVE = ("QUEUED", "RUNNING", "CANCELLING")
PRIVATE = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def b_segment(address):
    ip = ipaddress.IPv4Address(address)
    if not any(ip in network for network in PRIVATE):
        raise ValueError("自动 B 段探测需要 Ubuntu 网卡使用内网 IPv4 地址")
    return str(ipaddress.ip_network(f"{ip}/16", strict=False))


def verify_binary():
    if not BINARY.is_file() or hashlib.sha256(BINARY.read_bytes()).hexdigest() != SHA256:
        raise ValueError("fscan 1.8.4 文件缺失或校验失败")
    return str(BINARY)


def command(cidr, result_path, ports=PORTS):
    network = ipaddress.ip_network(cidr)
    if network.version != 4 or network.prefixlen < 16:
        raise ValueError("扫描范围需为 IPv4 /16 或更小网段")
    if not (network.is_loopback or any(network.subnet_of(n) for n in PRIVATE)):
        raise ValueError("扫描范围需为内网 IPv4")
    port_numbers = ports.split(",")
    if not port_numbers or len(port_numbers) > 32 or any(not p.isdigit() or not 1 <= int(p) <= 65535 for p in port_numbers):
        raise ValueError("端口参数无效")
    return [verify_binary(), "-h", str(network), "-m", "portscan", "-p", ports,
            "-t", "128", "-time", "1", "-nopoc", "-nobr", "-noredis", "-nocolor", "-o", str(result_path)]


def parse_results(text, cidr, ports=PORTS):
    network = ipaddress.ip_network(cidr)
    allowed_ports = {int(port) for port in ports.split(",")}
    hosts, found = set(), set()
    pattern = r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3}):(\d{1,5})\s+open\b"
    for match in re.finditer(pattern, text):
        try:
            ip = ipaddress.IPv4Address(match[1]); port = int(match[2])
        except ValueError:
            continue
        if ip in network and port in allowed_ports:
            hosts.add(str(ip)); found.add((str(ip), port))
    for raw in re.findall(r"\((?:icmp|ping)\)\s+Target\s+((?:\d{1,3}\.){3}\d{1,3})\s+is alive", text):
        try:
            ip = ipaddress.IPv4Address(raw)
        except ValueError:
            continue
        if ip in network: hosts.add(str(ip))
    return sorted(hosts, key=ipaddress.IPv4Address), [
        {"ip": ip, "port": port} for ip, port in sorted(found, key=lambda pair: (ipaddress.IPv4Address(pair[0]), pair[1]))]
