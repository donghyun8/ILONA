#!/usr/bin/env python3
"""Small TLS terminator for the Orin HTTP/WebSocket runtime.

The runtime stays on loopback HTTP so local Edge callbacks remain simple.
Phone traffic enters through this TLS listener and is forwarded byte-for-byte,
which also preserves WebSocket upgrades and MJPEG streaming.
"""

from __future__ import annotations

import argparse
import signal
import socket
import ssl
import threading
import time


class TlsTcpProxy:
    def __init__(
        self,
        *,
        listen_host: str,
        listen_port: int,
        upstream_host: str,
        upstream_port: int,
        cert_file: str,
        key_file: str,
    ) -> None:
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(cert_file, key_file)
        self.stop_event = threading.Event()
        self.listener: socket.socket | None = None

    def stop(self, *_args: object) -> None:
        self.stop_event.set()
        listener = self.listener
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass

    def serve_forever(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.listen_host, self.listen_port))
        listener.listen(128)
        listener.settimeout(1.0)
        self.listener = listener
        print(
            f"TLS proxy listening on {self.listen_host}:{self.listen_port} "
            f"-> {self.upstream_host}:{self.upstream_port}",
            flush=True,
        )
        while not self.stop_event.is_set():
            try:
                raw_client, _address = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.stop_event.is_set():
                    break
                raise
            thread = threading.Thread(
                target=self._handle_client,
                args=(raw_client,),
                daemon=True,
            )
            thread.start()

    def _handle_client(self, raw_client: socket.socket) -> None:
        try:
            client = self.context.wrap_socket(raw_client, server_side=True)
        except (OSError, ssl.SSLError):
            raw_client.close()
            return
        try:
            upstream = socket.create_connection(
                (self.upstream_host, self.upstream_port),
                timeout=5.0,
            )
            upstream.settimeout(None)
            client.settimeout(None)
        except OSError:
            client.close()
            return

        outbound = threading.Thread(
            target=self._pump,
            args=(client, upstream),
            daemon=True,
        )
        outbound.start()
        self._pump(upstream, client)
        outbound.join(timeout=1.0)
        for connection in (client, upstream):
            try:
                connection.close()
            except OSError:
                pass

    @staticmethod
    def _pump(source: socket.socket, target: socket.socket) -> None:
        try:
            while True:
                chunk = source.recv(64 * 1024)
                if not chunk:
                    break
                target.sendall(chunk)
        except (OSError, ssl.SSLError):
            pass
        finally:
            try:
                target.shutdown(socket.SHUT_WR)
            except OSError:
                pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen-host", default="0.0.0.0")
    parser.add_argument("--listen-port", type=int, default=8443)
    parser.add_argument("--upstream-host", default="127.0.0.1")
    parser.add_argument("--upstream-port", type=int, default=8000)
    parser.add_argument("--cert-file", required=True)
    parser.add_argument("--key-file", required=True)
    args = parser.parse_args()

    proxy = TlsTcpProxy(
        listen_host=args.listen_host,
        listen_port=args.listen_port,
        upstream_host=args.upstream_host,
        upstream_port=args.upstream_port,
        cert_file=args.cert_file,
        key_file=args.key_file,
    )
    signal.signal(signal.SIGTERM, proxy.stop)
    signal.signal(signal.SIGINT, proxy.stop)
    proxy.serve_forever()
    time.sleep(0.05)


if __name__ == "__main__":
    main()
