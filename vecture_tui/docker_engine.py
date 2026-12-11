"""Docker Engine wrapper around docker-py with safe exec_run and network inspection."""

from __future__ import annotations

from typing import Any

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.types import IPAMConfig, IPAMPool


class DockerEngineError(RuntimeError):
    """Raised when a Docker Engine operation fails."""


class DockerEngine:
    """Thin, testable facade over docker-py."""

    def __init__(self, client: docker.DockerClient | None = None) -> None:
        self._client = client

    @property
    def client(self) -> docker.DockerClient:
        if self._client is None:
            try:
                self._client = docker.from_env()
            except DockerException as exc:
                raise DockerEngineError(f"Unable to connect to Docker daemon: {exc}") from exc
        return self._client

    def ping(self) -> bool:
        """Return True if Docker daemon is reachable."""
        try:
            return bool(self.client.ping())
        except Exception:
            return False

    def host_summary(self) -> dict[str, Any]:
        """Return lightweight host summary (containers running, networks, version)."""
        try:
            version = self.client.version().get("Version", "unknown")
            containers = self.client.containers.list(all=True)
            running = sum(1 for c in containers if c.status == "running")
            networks = self.client.networks.list()
            return {
                "connected": True,
                "version": version,
                "containers_total": len(containers),
                "containers_running": running,
                "networks_total": len(networks),
            }
        except Exception as exc:
            return {"connected": False, "error": str(exc)}

    def list_networks(self) -> list[Any]:
        """List all Docker networks."""
        try:
            return self.client.networks.list()
        except DockerException as exc:
            raise DockerEngineError(f"Failed to list Docker networks: {exc}") from exc

    def get_network(self, name: str) -> Any | None:
        """Return a Docker network by name, or None if not found."""
        try:
            return self.client.networks.get(name)
        except NotFound:
            return None
        except DockerException as exc:
            raise DockerEngineError(f"Failed to inspect network '{name}': {exc}") from exc

    def list_live_cidrs(self) -> set[str]:
        """Extract all IPv4 CIDR subnets currently configured across Docker networks."""
        cidrs: set[str] = set()
        for net in self.list_networks():
            ipam = (net.attrs or {}).get("IPAM") or {}
            for cfg in ipam.get("Config") or []:
                subnet = cfg.get("Subnet")
                if subnet:
                    cidrs.add(subnet)
        return cidrs

    def create_bridge_network(
        self,
        name: str,
        cidr: str,
        internal: bool = False,
        enable_icc: bool = True,
        labels: dict[str, str] | None = None,
    ) -> Any:
        """Create a deterministic bridge network with IPAM CIDR and isolation flags."""
        existing = self.get_network(name)
        if existing is not None:
            return existing
        ipam_pool = IPAMPool(subnet=cidr)
        ipam_config = IPAMConfig(pool_configs=[ipam_pool])
        options = {
            "com.docker.network.bridge.enable_icc": "true" if enable_icc else "false",
        }
        try:
            return self.client.networks.create(
                name=name,
                driver="bridge",
                internal=internal,
                ipam=ipam_config,
                options=options,
                labels=labels or {"vecture.managed": "true"},
            )
        except APIError as exc:
            raise DockerEngineError(f"Failed to create network '{name}' ({cidr}): {exc}") from exc

    def list_containers(self, all_containers: bool = True) -> list[Any]:
        """List containers on the Docker host."""
        try:
            return self.client.containers.list(all=all_containers)
        except DockerException as exc:
            raise DockerEngineError(f"Failed to list containers: {exc}") from exc

    def get_container(self, name: str) -> Any | None:
        """Return a container by name, or None if not found."""
        try:
            return self.client.containers.get(name)
        except NotFound:
            return None
        except DockerException as exc:
            raise DockerEngineError(f"Failed to get container '{name}': {exc}") from exc

    def get_container_env(self, container: Any) -> dict[str, str]:
        """Parse KEY=VALUE environment entries from container.attrs['Config']['Env']."""
        env_list = ((container.attrs or {}).get("Config") or {}).get("Env") or []
        parsed: dict[str, str] = {}
        for item in env_list:
            if "=" in item:
                key, val = item.split("=", 1)
                parsed[key] = val
        return parsed

    def get_container_mounts(self, container: Any) -> list[dict[str, Any]]:
        """Return list of mount definitions from container.attrs['Mounts']."""
        return list((container.attrs or {}).get("Mounts") or [])

    def get_container_labels(self, container: Any) -> dict[str, str]:
        """Return label mapping from container.attrs['Config']['Labels']."""
        labels = ((container.attrs or {}).get("Config") or {}).get("Labels") or {}
        return dict(labels)

    def restart_container(self, container_name: str, timeout: int = 60) -> None:
        """Restart an existing container with an explicit stop timeout."""
        container = self.get_container(container_name)
        if container is None:
            raise DockerEngineError(f"Container '{container_name}' not found.")
        try:
            container.restart(timeout=timeout)
        except DockerException as exc:
            raise DockerEngineError(f"Failed to restart '{container_name}': {exc}") from exc

    def exec_in_container(
        self,
        container_name: str,
        cmd: list[str],
        environment: dict[str, str] | None = None,
        user: str = "",
    ) -> tuple[int, str]:
        """Execute a command inside a running container without shell interpolation."""
        container = self.get_container(container_name)
        if container is None:
            raise DockerEngineError(f"Container '{container_name}' not found.")
        try:
            result = container.exec_run(
                cmd=cmd,
                environment=environment,
                user=user,
                demux=False,
            )
            output = result.output.decode("utf-8", errors="replace") if result.output else ""
            return int(result.exit_code), output.strip()
        except DockerException as exc:
            raise DockerEngineError(f"exec_run failed in '{container_name}': {exc}") from exc
