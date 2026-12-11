"""Unit test suite for the Vecture CLI/TUI Control Plane."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import BUILTIN_LOCALES_DIR, Translator, set_language, t
from vecture_tui.main import run as cli_run
from vecture_tui.modules import (
    acronyms,
    audit_logs,
    databases,
    networks,
    organizations,
    rclone,
    topology,
)
from vecture_tui.validators import (
    generate_safe_password,
    validate_numeric_id,
    validate_org_acronym,
    validate_pkg_code,
    validate_port,
    validate_rclone_duration,
    validate_rclone_remote_name,
    validate_rclone_size,
    validate_sql_identifier,
    validate_vfs_cache_mode,
)


def _make_fake_container(
    name: str,
    status: str = "running",
    env_list: list[str] | None = None,
    networks_map: dict[str, dict[str, str]] | None = None,
    ports_map: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        status=status,
        attrs={
            "Config": {"Env": env_list or []},
            "NetworkSettings": {"Networks": networks_map or {}, "Ports": ports_map or {}},
        },
    )


def _make_fake_network(
    name: str,
    cidrs: list[str] | None = None,
    internal: bool = False,
    enable_icc: str = "true",
    containers: dict[str, dict[str, str]] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        attrs={
            "Internal": internal,
            "Options": {"com.docker.network.bridge.enable_icc": enable_icc},
            "IPAM": {"Config": [{"Subnet": c} for c in (cidrs or [])]},
            "Containers": containers or {},
        },
    )


class TestValidators(unittest.TestCase):
    def test_org_acronym_validation(self) -> None:
        self.assertTrue(validate_org_acronym("acme")[0])
        self.assertTrue(validate_org_acronym("org12")[0])
        self.assertFalse(validate_org_acronym("ab")[0])
        self.assertFalse(validate_org_acronym("toolong")[0])
        self.assertFalse(validate_org_acronym("ACME")[0])
        self.assertFalse(validate_org_acronym("cdv")[0])
        self.assertFalse(validate_org_acronym("gtw")[0])

    def test_pkg_and_sql_and_port_validators(self) -> None:
        self.assertTrue(validate_pkg_code("nxc")[0])
        self.assertTrue(validate_pkg_code("glpi")[0])
        self.assertFalse(validate_pkg_code("cdv")[0])
        self.assertTrue(validate_sql_identifier("usr_nxc")[0])
        self.assertFalse(validate_sql_identifier("123bad")[0])
        self.assertFalse(validate_sql_identifier("usr;drop")[0])
        self.assertTrue(validate_port(5432)[0])
        self.assertFalse(validate_port(0)[0])
        self.assertFalse(validate_port(70000)[0])

    def test_safe_password_generation(self) -> None:
        pw = generate_safe_password(24)
        self.assertEqual(len(pw), 24)
        self.assertNotIn("'", pw)
        self.assertNotIn('"', pw)


class TestCatalogAndAuditLogs(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "catalog.db"
        self.catalog = VectureCatalog(db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_seeded_acronyms_include_core_and_datavault(self) -> None:
        codes = {row["code"] for row in self.catalog.list_acronyms()}
        for required in ("dtz", "egb", "uob", "cdv", "apm", "std", "iso", "pgs", "mdb", "mng", "vlk", "rcl", "nxc"):
            self.assertIn(required, codes)

    def test_ipam_cidr_allocation_skips_used_subnets(self) -> None:
        live = {"10.201.0.0/24", "10.201.1.0/24"}
        next_cidr = self.catalog.allocate_next_cidr(live)
        self.assertEqual(next_cidr, "10.201.2.0/24")

    def test_audit_export_json_and_markdown(self) -> None:
        organizations.register_organization(self.catalog, "acme", "Acme Corp", "/opt/vecture/orgs/acme")
        json_out = Path(self.tmp.name) / "audit.json"
        md_out = Path(self.tmp.name) / "audit.md"

        audit_logs.export_audit_report(self.catalog, json_out, fmt="json", org_acronym="acme")
        audit_logs.export_audit_report(self.catalog, md_out, fmt="md", org_acronym="acme")

        parsed = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["action"], "REGISTER_ORG")
        self.assertIn("REGISTER_ORG", md_out.read_text(encoding="utf-8"))


class TestOrganizationsAndAcronyms(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = VectureCatalog(db_path=Path(self.tmp.name) / "catalog.db")
        self.engine = MagicMock(spec=DockerEngine)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_register_and_correlate_live_status(self) -> None:
        organizations.register_organization(self.catalog, "acme", "Acme Corp", "/opt/vecture/orgs/acme")
        with self.assertRaises(ValueError):
            organizations.register_organization(self.catalog, "acme", "Dup", "/tmp/dup")

        self.engine.list_containers.return_value = [
            _make_fake_container("acme-gtw-cfd", "running"),
            _make_fake_container("acme-gtw-npm", "running"),
            _make_fake_container("acme-cdv-pgs", "running"),
            _make_fake_container("acme-nxc-std-app", "running"),
            _make_fake_container("acme-erp-iso-app", "exited"),
        ]
        rows = organizations.list_organizations_status(self.catalog, self.engine)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["egb_status"], "2/2 up")
        self.assertEqual(rows[0]["cdv_status"], "1/1 up")
        self.assertEqual(rows[0]["apm_count"], 2)

    def test_acronym_registration(self) -> None:
        res = acronyms.register_acronym(self.catalog, "glp", "app", "GLPI ITSM")
        self.assertEqual(res["code"], "glp")
        apps = acronyms.list_acronyms_filtered(self.catalog, category="app")
        self.assertTrue(any(row["code"] == "glp" for row in apps))

    def test_unregister_organization_requires_zero_containers(self) -> None:
        organizations.register_organization(self.catalog, "acme", "Acme Corp", "/opt/vecture/orgs/acme")
        self.engine.list_containers.return_value = [_make_fake_container("acme-cdv-pgs", "running")]
        with self.assertRaises(ValueError):
            organizations.unregister_organization(self.catalog, self.engine, "acme")

        self.engine.list_containers.return_value = []
        self.assertTrue(organizations.unregister_organization(self.catalog, self.engine, "acme"))
        self.assertIsNone(self.catalog.get_organization("acme"))


class TestNetworksAndIsolationAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = VectureCatalog(db_path=Path(self.tmp.name) / "catalog.db")
        self.engine = MagicMock(spec=DockerEngine)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_init_uob_and_org_and_apm_networks(self) -> None:
        self.engine.get_network.return_value = None
        self.engine.list_live_cidrs.return_value = set()

        uob = networks.init_uob_network(self.catalog, self.engine)
        self.assertTrue(uob["created"])
        self.engine.create_bridge_network.assert_called_with(
            name="global-uob-net",
            cidr="172.21.0.0/16",
            internal=False,
            enable_icc=False,
            labels={"vecture.managed": "true", "vecture.layer": "uob"},
        )

        created = networks.init_org_networks(self.catalog, self.engine, "acme")
        self.assertEqual([item["cidr"] for item in created], ["172.19.0.0/24", "172.20.0.0/29", "172.18.0.0/28"])
        self.assertTrue(created[2]["internal"])

        apm = networks.create_apm_network(self.catalog, self.engine, "acme", "nxc")
        self.assertEqual(apm["network_name"], "acme-nxc-net")
        self.assertEqual(apm["cidr"], "172.18.0.16/28")
        self.assertTrue(apm["internal"])

    def test_custom_ipam_base_octet_and_preview(self) -> None:
        self.engine.list_live_cidrs.return_value = set()
        networks.set_base_octet(self.catalog, 22)
        preview = networks.preview_next_cidrs(self.catalog, self.engine)
        self.assertEqual(
            preview,
            {
                "uob": "172.25.0.0/16",
                "dtz": "172.23.0.0/24",
                "egb": "172.24.0.0/29",
                "cdv": "172.22.0.0/28",
                "apm": "172.22.0.16/28",
            },
        )
        with self.assertRaises(ValueError):
            networks.set_base_octet(self.catalog, 15)
        with self.assertRaises(ValueError):
            networks.set_base_octet(self.catalog, 29)

    def test_docker_bridge_overlap_triggers_clean_fallback(self) -> None:
        self.engine.get_network.return_value = None
        self.engine.list_live_cidrs.return_value = {"172.18.0.0/16"}
        created = networks.init_org_networks(self.catalog, self.engine, "sgpt")
        self.assertEqual([item["cidr"] for item in created], ["172.19.0.0/24", "172.20.0.0/29", "172.22.0.0/28"])
        self.assertIsNotNone(created[2]["note"])

    def test_full_base_ip_with_third_octet_increment(self) -> None:
        self.engine.list_live_cidrs.return_value = set()
        networks.set_ipam_config(self.catalog, "10.200.0.0", increment_octet=3)
        preview = networks.preview_next_cidrs(self.catalog, self.engine)
        self.assertEqual(
            preview,
            {
                "uob": "10.200.3.0/24",
                "dtz": "10.200.1.0/24",
                "egb": "10.200.2.0/29",
                "cdv": "10.200.0.0/28",
                "apm": "10.200.0.16/28",
            },
        )

    def test_isolation_audit_detects_violations_and_passes_clean(self) -> None:
        self.engine.list_networks.return_value = [
            _make_fake_network("global-uob-net", ["172.20.0.0/16"], internal=False, enable_icc="true"),
            _make_fake_network(
                "acme-dtz-net",
                ["172.18.0.0/24"],
                internal=False,
                containers={
                    "1": {"Name": "acme-cdv-mng"},
                    "2": {"Name": "acme-gtw-cfd"},
                    "3": {"Name": "acme-cdv-rcl"},
                },
            ),
            _make_fake_network("acme-cdv-net", ["172.17.0.0/28"], internal=False),
        ]
        findings = networks.audit_isolation(self.catalog, self.engine)
        rules = {f["rule"] for f in findings}
        self.assertEqual(
            rules,
            {"UOB_ICC_ENABLED", "CDV_NOT_INTERNAL", "ENGINE_IN_DTZ_OR_UOB", "CFD_IN_DTZ", "RCLONE_IN_DTZ"},
        )

        # Now compliant topology
        self.engine.list_networks.return_value = [
            _make_fake_network("global-uob-net", ["172.20.0.0/16"], internal=False, enable_icc="false"),
            _make_fake_network("acme-dtz-net", ["172.18.0.0/24"], internal=False, containers={"1": {"Name": "acme-cdv-amb"}}),
            _make_fake_network("acme-cdv-net", ["172.17.0.0/28"], internal=True, containers={"2": {"Name": "acme-cdv-pgs"}}),
        ]
        self.engine.list_containers.return_value = []
        self.assertEqual(networks.audit_isolation(self.catalog, self.engine), [])

        # Host port published triggers HOST_PORT_PUBLISHED
        self.engine.list_containers.return_value = [
            _make_fake_container(
                "acme-nxc-iso-amb",
                ports_map={"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]},
            )
        ]
        port_findings = networks.audit_isolation(self.catalog, self.engine)
        self.assertEqual({f["rule"] for f in port_findings}, {"HOST_PORT_PUBLISHED"})

    def test_sync_ipam_with_docker_prunes_stale_subnets(self) -> None:
        self.catalog.record_subnet("acme-dtz-net", "acme", "172.19.0.0/24", "dtz", False)
        self.catalog.record_subnet("old-net", "acme", "172.19.1.0/24", "dtz", False)
        self.engine.list_networks.return_value = [_make_fake_network("acme-dtz-net", ["172.19.0.0/24"])]
        pruned = networks.sync_ipam_with_docker(self.catalog, self.engine)
        self.assertEqual(pruned, ["old-net"])
        remaining = [r["network_name"] for r in self.catalog.list_subnets()]
        self.assertEqual(remaining, ["acme-dtz-net"])


class TestDatabasesStreamsAndTopology(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = VectureCatalog(db_path=Path(self.tmp.name) / "catalog.db")
        self.engine = MagicMock(spec=DockerEngine)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_provision_postgres_role_never_logs_or_passes_secret_in_argv(self) -> None:
        pg_container = _make_fake_container(
            "acme-cdv-pgs",
            env_list=["POSTGRES_USER=postgres", "POSTGRES_PASSWORD=supersecretroot"],
        )
        self.engine.get_container.return_value = pg_container
        self.engine.get_container_env.return_value = {
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "supersecretroot",
        }
        self.engine.exec_in_container.return_value = (0, "CREATE ROLE\nALTER ROLE")

        creds = databases.provision_postgres_role(
            self.catalog,
            self.engine,
            "acme",
            "usr_nxc",
            database_name="db_nxc",
        )
        self.assertEqual(creds["DB_HOST"], "acme-cdv-amb")
        self.assertEqual(creds["DB_PORT"], 5432)
        self.assertEqual(creds["DB_USER"], "usr_nxc")
        self.assertEqual(len(creds["DB_PASSWORD"]), 24)

        # Ensure neither root password nor generated password was placed in command argv
        for call in self.engine.exec_in_container.call_args_list:
            cmd = call.args[1]
            cmd_joined = " ".join(cmd)
            self.assertNotIn("supersecretroot", cmd_joined)
            self.assertNotIn(creds["DB_PASSWORD"], cmd_joined)

        # Ensure audit log never persists secrets
        logs = self.catalog.list_change_logs(org_acronym="acme", module="DB")
        self.assertEqual(len(logs), 1)
        self.assertNotIn(creds["DB_PASSWORD"], logs[0]["details"])
        self.assertNotIn("supersecretroot", logs[0]["details"])

    def test_provision_mongo_user_zero_argv_secrets(self) -> None:
        mng_c = _make_fake_container("acme-cdv-mng")
        self.engine.get_container.return_value = mng_c
        self.engine.get_container_env.return_value = {
            "MONGO_INITDB_ROOT_USERNAME": "cdv_admin",
            "MONGO_INITDB_ROOT_PASSWORD": "mngrootsecret",
        }
        self.engine.exec_in_container.return_value = (0, "OK")

        mng_creds = databases.provision_mongo_user(self.catalog, self.engine, "acme", "usr_ovl", "db_ovl")
        self.assertEqual(mng_creds["DB_HOST"], "acme-cdv-amb")
        self.assertEqual(mng_creds["DB_PORT"], 27017)
        self.assertEqual(len(mng_creds["DB_PASSWORD"]), 24)

        for call in self.engine.exec_in_container.call_args_list:
            cmd_joined = " ".join(call.args[1])
            self.assertNotIn("mngrootsecret", cmd_joined)
            self.assertNotIn(mng_creds["DB_PASSWORD"], cmd_joined)

        for row in self.catalog.list_change_logs(org_acronym="acme", module="DB"):
            self.assertNotIn(mng_creds["DB_PASSWORD"], row["details"])

    def test_enable_ddl_serializer_and_toggle_tcp_stream_and_topology(self) -> None:
        pg_container = _make_fake_container("acme-cdv-pgs")
        amb_container = _make_fake_container(
            "acme-cdv-amb",
            networks_map={"acme-dtz-net": {"IPAddress": "10.201.0.5"}},
        )
        self.engine.get_container.side_effect = lambda name: (
            pg_container if name == "acme-cdv-pgs" else amb_container if name == "acme-cdv-amb" else None
        )
        self.engine.get_container_env.return_value = {"POSTGRES_PASSWORD": "root"}
        self.engine.exec_in_container.return_value = (0, "OK")

        res_ddl = databases.enable_ddl_serializer(self.catalog, self.engine, "acme", "db_nxc")
        self.assertEqual(res_ddl["trigger"], "vecture_ddl_serialize_trg")

        res_on = databases.toggle_tcp_stream(
            self.catalog, self.engine, "acme", "acme-cdv-amb", "acme-cdv-pgs", 5432, enable=True
        )
        self.assertTrue(res_on["enabled"])

        # Topology shows [TCP EXPOSED] port on acme-cdv-amb
        self.catalog.register_organization("acme", "Acme Corp", "/opt/vecture/orgs/acme")
        self.engine.list_containers.return_value = [amb_container]
        topo = topology.build_topology_data(self.catalog, self.engine)
        self.assertEqual(topo["acme"][0]["exposed_ports"], [5432])

        # Disable stream
        res_off = databases.toggle_tcp_stream(
            self.catalog, self.engine, "acme", "acme-cdv-amb", "acme-cdv-pgs", 5432, enable=False
        )
        self.assertFalse(res_off["enabled"])
        topo_after = topology.build_topology_data(self.catalog, self.engine)
        self.assertEqual(topo_after["acme"][0]["exposed_ports"], [])

    def test_ssh_tunnel_command_binds_loopback(self) -> None:
        cmd = topology.build_ssh_tunnel_command(15432, "10.201.2.4", 5432, "ops", "192.0.2.10")
        self.assertEqual(cmd, "ssh -N -L 127.0.0.1:15432:10.201.2.4:5432 ops@192.0.2.10")
        with self.assertRaises(ValueError):
            topology.build_ssh_tunnel_command(99999, "10.201.2.4", 5432, "ops", "192.0.2.10")

    def test_list_cdv_engines_covers_mongo_and_rclone(self) -> None:
        self.engine.get_container.side_effect = lambda name: (
            _make_fake_container(name, "running") if name.endswith(("-mng", "-rcl")) else None
        )
        rows = {r["container"]: r["status"] for r in databases.list_cdv_engines_status(self.engine, "acme")}
        self.assertEqual(rows["acme-cdv-mng"], "running")
        self.assertEqual(rows["acme-cdv-rcl"], "running")
        self.assertEqual(rows["acme-cdv-pgs"], "missing")

    def test_cli_headless_logs_and_version(self) -> None:
        db_file = Path(self.tmp.name) / "cli.db"
        cat = VectureCatalog(db_path=db_file)
        cat.log_change("acme", "ORG", "REGISTER_ORG", "acme", {"test": True}, "SUCCESS")
        code = cli_run(["--db", str(db_file), "logs", "--org", "acme"])
        self.assertEqual(code, 0)


class TestI18n(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        set_language("en")

    def tearDown(self) -> None:
        set_language("en")
        self.tmp.cleanup()

    def test_builtin_en_and_es_translations(self) -> None:
        self.assertEqual(t("menu.main.exit"), "Exit")
        set_language("es")
        self.assertEqual(t("menu.main.exit"), "Salir")
        self.assertIn("Organizaciones", t("menu.main.orgs"))

    def test_dropin_user_locale_discovery_and_fallback(self) -> None:
        user_locales = Path(self.tmp.name) / "locales"
        user_locales.mkdir(parents=True, exist_ok=True)
        (user_locales / "fr.json").write_text(
            json.dumps(
                {
                    "_meta": {"code": "fr", "name": "Français"},
                    "menu.main.exit": "Quitter",
                }
            ),
            encoding="utf-8",
        )
        tr = Translator(builtin_dir=BUILTIN_LOCALES_DIR, user_dir=user_locales)
        codes = {loc["code"]: loc["source"] for loc in tr.available_locales()}
        self.assertEqual(codes["en"], "builtin")
        self.assertEqual(codes["es"], "builtin")
        self.assertEqual(codes["fr"], "user")

        tr.set_language("fr")
        self.assertEqual(tr.t("menu.main.exit"), "Quitter")
        # Unspecified keys in partial locale fall back cleanly to English
        self.assertEqual(tr.t("common.back_to_main"), "Back to main menu")

    def test_cli_lang_flag_es(self) -> None:
        db_file = Path(self.tmp.name) / "i18n.db"
        cat = VectureCatalog(db_path=db_file)
        cat.log_change("acme", "ORG", "REGISTER_ORG", "acme", {"lang": "es"}, "SUCCESS")
        code = cli_run(["--db", str(db_file), "--lang", "es", "logs", "--org", "acme"])
        self.assertEqual(code, 0)

    def test_en_and_es_locale_key_parity(self) -> None:
        en_data = json.loads((BUILTIN_LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
        es_data = json.loads((BUILTIN_LOCALES_DIR / "es.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en_data.keys()), set(es_data.keys()))


class TestRcloneModule(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = VectureCatalog(db_path=Path(self.tmp.name) / "test.db")
        self.engine = MagicMock(spec=DockerEngine)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rclone_validators(self) -> None:
        self.assertTrue(validate_rclone_remote_name("s3prod")[0])
        self.assertTrue(validate_rclone_remote_name("cf-r2_eu")[0])
        self.assertFalse(validate_rclone_remote_name("bad:name")[0])
        self.assertFalse(validate_rclone_remote_name("1startsdigit")[0])

        for mode in ("full", "writes", "minimal", "off"):
            self.assertTrue(validate_vfs_cache_mode(mode)[0])
        self.assertFalse(validate_vfs_cache_mode("invalid")[0])

        self.assertTrue(validate_rclone_size("20G")[0])
        self.assertTrue(validate_rclone_size("512M")[0])
        self.assertFalse(validate_rclone_size("20GB")[0])

        self.assertTrue(validate_rclone_duration("15s")[0])
        self.assertTrue(validate_rclone_duration("24h")[0])
        self.assertFalse(validate_rclone_duration("15sec")[0])

        self.assertTrue(validate_numeric_id("33")[0])
        self.assertFalse(validate_numeric_id("-1")[0])
        self.assertFalse(validate_numeric_id("70000")[0])

    def test_s3_remote_lifecycle_and_zero_secret_logging(self) -> None:
        config_dir = Path(self.tmp.name) / "rclone"
        ak = "AKIAIOSFODNN7EXAMPLEKEY"
        sk = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"

        res = rclone.configure_s3_remote(
            catalog=self.catalog,
            org_acronym="acme",
            config_dir=config_dir,
            remote_name="s3prod",
            provider="Minio",
            access_key_id=ak,
            secret_access_key=sk,
            region="us-east-1",
            endpoint="https://s3.internal.local",
            acl="private",
            force_path_style=True,
        )
        self.assertEqual(res["remote_name"], "s3prod")
        conf_path = config_dir / "rclone.conf"
        self.assertTrue(conf_path.exists())
        conf_text = conf_path.read_text(encoding="utf-8")
        self.assertIn("[s3prod]", conf_text)
        self.assertIn("force_path_style = true", conf_text)
        self.assertIn(sk, conf_text)

        remotes = rclone.list_rclone_remotes(conf_path)
        self.assertEqual(len(remotes), 1)
        self.assertEqual(remotes[0]["name"], "s3prod")
        self.assertEqual(remotes[0]["provider"], "Minio")
        self.assertEqual(remotes[0]["access_key_masked"], "AKIA****EY")
        self.assertNotIn(ak, json.dumps(remotes))
        self.assertNotIn(sk, json.dumps(remotes))

        logs = self.catalog.list_change_logs(org_acronym="acme", module="RCLONE")
        self.assertEqual(len(logs), 1)
        self.assertNotIn(ak, logs[0]["details"])
        self.assertNotIn(sk, logs[0]["details"])

        deleted = rclone.delete_rclone_remote(self.catalog, "acme", config_dir, "s3prod")
        self.assertTrue(deleted)
        self.assertEqual(rclone.list_rclone_remotes(conf_path), [])

        # Backblaze B2 S3 alias maps to official Rclone S3 provider 'Other'
        b2_res = rclone.configure_s3_remote(
            catalog=self.catalog,
            org_acronym="acme",
            config_dir=config_dir,
            remote_name="b2prod",
            provider="Backblaze",
            access_key_id=ak,
            secret_access_key=sk,
            region="us-east-005",
            endpoint="https://s3.us-east-005.backblazeb2.com",
        )
        self.assertEqual(b2_res["provider"], "Other")

    def test_configure_rclone_vfs_preserves_env_comments_and_rejects_bad_values(self) -> None:
        env_path = Path(self.tmp.name) / ".env"
        env_path.write_text(
            "# Header comment\n"
            "ORG_NAME=acme\n"
            "RCLONE_REMOTE_TARGET=/remote\n"
            "RCLONE_VFS_CACHE_MAX_SIZE=20G\n",
            encoding="utf-8",
        )

        saved = rclone.configure_rclone_vfs(
            catalog=self.catalog,
            org_acronym="acme",
            env_path=env_path,
            updates={
                "RCLONE_REMOTE_TARGET": "s3prod:vecture-acme",
                "RCLONE_VFS_CACHE_MODE": "writes",
                "RCLONE_VFS_CACHE_MAX_SIZE": "50G",
                "RCLONE_UID": "1000",
            },
        )
        self.assertEqual(saved["RCLONE_VFS_CACHE_MODE"], "writes")
        text = env_path.read_text(encoding="utf-8")
        self.assertIn("# Header comment", text)
        self.assertIn("ORG_NAME=acme", text)
        self.assertIn("RCLONE_REMOTE_TARGET=s3prod:vecture-acme", text)
        self.assertIn("RCLONE_VFS_CACHE_MODE=writes", text)
        self.assertIn("RCLONE_VFS_CACHE_MAX_SIZE=50G", text)
        self.assertIn("RCLONE_UID=1000", text)

        with self.assertRaises(ValueError):
            rclone.configure_rclone_vfs(
                self.catalog,
                "acme",
                env_path,
                {"RCLONE_VFS_CACHE_MODE": "invalid-mode"},
            )
        with self.assertRaises(ValueError):
            rclone.configure_rclone_vfs(
                self.catalog,
                "acme",
                env_path,
                {"UNKNOWN_VAR": "x"},
            )

    def test_inspect_and_test_rclone_remote_with_mocked_engine(self) -> None:
        fake_c = _make_fake_container("acme-cdv-rcl", status="running")
        fake_c.attrs["State"] = {"Status": "running", "Health": {"Status": "healthy"}}
        self.engine.get_container.return_value = fake_c
        self.engine.get_container_mounts.return_value = [
            {"Destination": "/config/rclone", "Source": "/opt/vecture/orgs/acme/datavault/rclone"}
        ]
        self.engine.get_container_labels.return_value = {
            "com.docker.compose.project.working_dir": "/opt/vecture/orgs/acme/datavault"
        }
        self.engine.get_container_env.return_value = {
            "RCLONE_REMOTE_TARGET": "s3prod:acme",
            "RCLONE_VFS_CACHE_MODE": "full",
            "RCLONE_VFS_CACHE_MAX_SIZE": "20G",
        }
        self.engine.exec_in_container.side_effect = [
            (0, "MOUNTED"),
            (0, "4.2G"),
            (0, "rclone v1.76.1"),
            (0, "          -1 2026-12-11 18:00:00        -1 acme-bucket"),
        ]

        info = rclone.inspect_rclone_status(self.engine, "acme")
        self.assertEqual(info["status"], "running")
        self.assertEqual(info["health"], "healthy")
        self.assertEqual(info["fuse_mount"], "MOUNTED")
        self.assertEqual(info["cache_usage"], "4.2G")
        self.assertEqual(info["vfs_env"]["RCLONE_VFS_CACHE_MODE"], "full")
        self.assertEqual(info["config_dir"], "/opt/vecture/orgs/acme/datavault/rclone")

        ok_test, out_test = rclone.test_rclone_remote(self.catalog, self.engine, "acme", "s3prod:")
        self.assertTrue(ok_test)
        self.assertIn("acme-bucket", out_test)


if __name__ == "__main__":
    unittest.main()
