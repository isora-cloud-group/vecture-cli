"""Database role provisioning, DDL serializer triggers, and dynamic Nginx TCP streams."""

from __future__ import annotations

import re
from typing import Any

import questionary
from questionary import Choice
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from vecture_tui.catalog import VectureCatalog
from vecture_tui.docker_engine import DockerEngine, DockerEngineError
from vecture_tui.i18n import t
from vecture_tui.theme import VECTURE_PROMPT_STYLE, clear_screen, new_table, select_with_footer, wait_back
from vecture_tui.validators import (
    generate_safe_password,
    validate_org_acronym,
    validate_port,
    validate_sql_identifier,
)

_CONTAINER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")

_DDL_SERIALIZER_SQL = """
CREATE OR REPLACE FUNCTION vecture_ddl_serializer()
RETURNS event_trigger
LANGUAGE plpgsql
AS $$
BEGIN
    -- Global advisory lock serializes concurrent schema migrations cleanly.
    PERFORM pg_advisory_xact_lock(728391045);
END;
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_event_trigger WHERE evtname = 'vecture_ddl_serialize_trg'
    ) THEN
        CREATE EVENT TRIGGER vecture_ddl_serialize_trg
        ON ddl_command_start
        EXECUTE FUNCTION vecture_ddl_serializer();
    END IF;
END;
$$;
""".strip()


def _resolve_pg_admin(container_env: dict[str, str]) -> tuple[str, str]:
    """Extract PostgreSQL superuser credentials from live container environment."""
    pg_password = container_env.get("POSTGRES_PASSWORD") or container_env.get("PGPASSWORD")
    if not pg_password:
        raise ValueError("POSTGRES_PASSWORD was not found in the target container environment.")
    pg_user = container_env.get("POSTGRES_USER") or "postgres"
    ok, msg = validate_sql_identifier(pg_user)
    if not ok:
        raise ValueError(f"Unsafe POSTGRES_USER in container environment: {msg}")
    return pg_user, pg_password


def provision_postgres_role(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    role_name: str,
    database_name: str | None = None,
) -> dict[str, Any]:
    """Provision an application PostgreSQL role with CREATEDB and lock_timeout='0'."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(role_name)
    if not ok:
        raise ValueError(msg)

    if database_name:
        ok, msg = validate_sql_identifier(database_name)
        if not ok:
            raise ValueError(msg)

    pg_container_name = f"{acr}-cdv-pgs"
    container = engine.get_container(pg_container_name)
    if container is None:
        raise DockerEngineError(f"PostgreSQL CDV container '{pg_container_name}' was not found.")

    env = engine.get_container_env(container)
    pg_admin, pg_admin_pass = _resolve_pg_admin(env)
    generated_password = generate_safe_password(24)

    sql_lines = [
        "DO $$ BEGIN",
        f"  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role_name}') THEN",
        f"    CREATE ROLE {role_name} WITH LOGIN CREATEDB PASSWORD '{generated_password}';",
        "  ELSE",
        f"    ALTER ROLE {role_name} WITH LOGIN CREATEDB PASSWORD '{generated_password}';",
        "  END IF;",
        "END $$;",
        f"ALTER ROLE {role_name} SET lock_timeout = '0';",
    ]
    if database_name:
        sql_lines.extend(
            [
                "DO $$ BEGIN",
                f"  IF NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '{database_name}') THEN",
                f"    PERFORM 1;",
                "  END IF;",
                "END $$;",
            ]
        )

    # Pass SQL and credentials strictly via environment variables so passwords never enter CLI argv.
    script = 'printf "%s\n" "$VECTURE_SQL" | psql -v ON_ERROR_STOP=1 -U "$PGADMIN" -d postgres'
    exec_env: dict[str, str] = {
        "PGPASSWORD": pg_admin_pass,
        "PGADMIN": pg_admin,
        "VECTURE_SQL": "\n".join(sql_lines),
    }
    exit_code, output = engine.exec_in_container(
        pg_container_name,
        ["sh", "-c", script],
        environment=exec_env,
    )
    if exit_code != 0:
        catalog.log_change(
            org_acronym=acr,
            module="DB",
            action="PROVISION_PG_ROLE",
            target=f"{pg_container_name}/{role_name}",
            details={"error": output[:300]},
            status="ERROR",
        )
        raise DockerEngineError(f"psql failed (exit {exit_code}): {output}")

    if database_name:
        db_create_script = (
            'psql -v ON_ERROR_STOP=1 -U "$PGADMIN" -d postgres -tAc '
            '"SELECT 1 FROM pg_database WHERE datname = \'$TARGET_DB\'" | grep -qx 1 '
            '|| psql -v ON_ERROR_STOP=1 -U "$PGADMIN" -d postgres -c '
            '"CREATE DATABASE $TARGET_DB OWNER $TARGET_ROLE;"'
        )
        db_code, db_out = engine.exec_in_container(
            pg_container_name,
            ["sh", "-c", db_create_script],
            environment={
                "PGPASSWORD": pg_admin_pass,
                "PGADMIN": pg_admin,
                "TARGET_DB": database_name,
                "TARGET_ROLE": role_name,
            },
        )
        if db_code != 0:
            raise DockerEngineError(f"Failed creating database '{database_name}': {db_out}")

    ambassador_host = f"{acr}-cdv-amb"
    catalog.log_change(
        org_acronym=acr,
        module="DB",
        action="PROVISION_PG_ROLE",
        target=f"{pg_container_name}/{role_name}",
        details={
            "db_host": ambassador_host,
            "db_port": 5432,
            "database": database_name or "",
            "createdb": True,
            "lock_timeout": "0",
        },
        status="SUCCESS",
    )
    return {
        "DB_HOST": ambassador_host,
        "DB_PORT": 5432,
        "DB_NAME": database_name or role_name,
        "DB_USER": role_name,
        "DB_PASSWORD": generated_password,
    }


def provision_mariadb_user(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    username: str,
    database_name: str,
) -> dict[str, Any]:
    """Provision a MariaDB database and user inside <org>-cdv-mdb."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(username)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(database_name)
    if not ok:
        raise ValueError(msg)

    mdb_container = f"{acr}-cdv-mdb"
    container = engine.get_container(mdb_container)
    if container is None:
        raise DockerEngineError(f"MariaDB CDV container '{mdb_container}' was not found.")

    env = engine.get_container_env(container)
    root_pw = env.get("MARIADB_ROOT_PASSWORD") or env.get("MYSQL_ROOT_PASSWORD")
    if not root_pw:
        raise ValueError("MARIADB_ROOT_PASSWORD was not found in the target container environment.")

    generated_password = generate_safe_password(24)
    sql = "\n".join(
        [
            f"CREATE DATABASE IF NOT EXISTS `{database_name}`;",
            f"CREATE USER IF NOT EXISTS '{username}'@'%' IDENTIFIED BY '{generated_password}';",
            f"ALTER USER '{username}'@'%' IDENTIFIED BY '{generated_password}';",
            f"GRANT ALL PRIVILEGES ON `{database_name}`.* TO '{username}'@'%';",
            "FLUSH PRIVILEGES;",
        ]
    )

    script = 'printf "%s\n" "$VECTURE_SQL" | mariadb -u root'
    exit_code, output = engine.exec_in_container(
        mdb_container,
        ["sh", "-c", script],
        environment={"MYSQL_PWD": root_pw, "VECTURE_SQL": sql},
    )
    if exit_code != 0:
        catalog.log_change(
            org_acronym=acr,
            module="DB",
            action="PROVISION_MDB_USER",
            target=f"{mdb_container}/{username}",
            details={"error": output[:300]},
            status="ERROR",
        )
        raise DockerEngineError(f"mariadb failed (exit {exit_code}): {output}")

    ambassador_host = f"{acr}-cdv-amb"
    catalog.log_change(
        org_acronym=acr,
        module="DB",
        action="PROVISION_MDB_USER",
        target=f"{mdb_container}/{username}",
        details={"db_host": ambassador_host, "db_port": 3306, "database": database_name},
        status="SUCCESS",
    )
    return {
        "DB_HOST": ambassador_host,
        "DB_PORT": 3306,
        "DB_NAME": database_name,
        "DB_USER": username,
        "DB_PASSWORD": generated_password,
    }


def provision_mongo_user(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    username: str,
    database_name: str,
) -> dict[str, Any]:
    """Provision a MongoDB user with readWrite role on <database_name> inside <org>-cdv-mng."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(username)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(database_name)
    if not ok:
        raise ValueError(msg)

    mng_container = f"{acr}-cdv-mng"
    container = engine.get_container(mng_container)
    if container is None:
        raise DockerEngineError(f"MongoDB CDV container '{mng_container}' was not found.")

    env = engine.get_container_env(container)
    root_user = env.get("MONGO_INITDB_ROOT_USERNAME") or "cdv_admin"
    root_pw = env.get("MONGO_INITDB_ROOT_PASSWORD")
    if not root_pw:
        raise ValueError("MONGO_INITDB_ROOT_PASSWORD was not found in the target container environment.")

    generated_password = generate_safe_password(24)
    js = (
        "const dbName = process.env.TARGET_DB; "
        "const u = process.env.NEW_USER; "
        "const p = process.env.NEW_PASS; "
        "const target = db.getSiblingDB(dbName); "
        "try { target.createUser({ user: u, pwd: p, roles: [{ role: 'readWrite', db: dbName }] }); } "
        "catch (e) { if (String(e).includes('already exists')) { "
        "target.updateUser(u, { pwd: p, roles: [{ role: 'readWrite', db: dbName }] }); "
        "} else { throw e; } }"
    )
    script = (
        'mongosh --quiet --username "$MNG_ROOT_USER" --password "$MNG_ROOT_PASS" '
        '--authenticationDatabase admin --eval "$VECTURE_MNG_JS"'
    )
    exit_code, output = engine.exec_in_container(
        mng_container,
        ["sh", "-c", script],
        environment={
            "MNG_ROOT_USER": root_user,
            "MNG_ROOT_PASS": root_pw,
            "TARGET_DB": database_name,
            "NEW_USER": username,
            "NEW_PASS": generated_password,
            "VECTURE_MNG_JS": js,
        },
    )
    if exit_code != 0:
        catalog.log_change(
            org_acronym=acr,
            module="DB",
            action="PROVISION_MNG_USER",
            target=f"{mng_container}/{username}",
            details={"error": output[:300]},
            status="ERROR",
        )
        raise DockerEngineError(f"mongosh failed (exit {exit_code}): {output}")

    ambassador_host = f"{acr}-cdv-amb"
    catalog.log_change(
        org_acronym=acr,
        module="DB",
        action="PROVISION_MNG_USER",
        target=f"{mng_container}/{username}",
        details={"db_host": ambassador_host, "db_port": 27017, "database": database_name},
        status="SUCCESS",
    )
    return {
        "DB_HOST": ambassador_host,
        "DB_PORT": 27017,
        "DB_NAME": database_name,
        "DB_USER": username,
        "DB_PASSWORD": generated_password,
    }


def enable_ddl_serializer(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str,
    database_name: str,
) -> dict[str, Any]:
    """Install the DDL serialization event trigger on the target PostgreSQL database."""
    acr = org_acronym.strip().lower()
    ok, msg = validate_org_acronym(acr)
    if not ok:
        raise ValueError(msg)

    ok, msg = validate_sql_identifier(database_name)
    if not ok:
        raise ValueError(msg)

    pg_container_name = f"{acr}-cdv-pgs"
    container = engine.get_container(pg_container_name)
    if container is None:
        raise DockerEngineError(f"PostgreSQL CDV container '{pg_container_name}' was not found.")

    env = engine.get_container_env(container)
    pg_admin, pg_admin_pass = _resolve_pg_admin(env)

    script = 'printf "%s\n" "$DDL_SQL" | psql -v ON_ERROR_STOP=1 -U "$PGADMIN" -d "$TARGET_DB"'
    exit_code, output = engine.exec_in_container(
        pg_container_name,
        ["sh", "-c", script],
        environment={
            "PGPASSWORD": pg_admin_pass,
            "PGADMIN": pg_admin,
            "TARGET_DB": database_name,
            "DDL_SQL": _DDL_SERIALIZER_SQL,
        },
    )
    if exit_code != 0:
        catalog.log_change(
            org_acronym=acr,
            module="DB",
            action="ENABLE_DDL_SERIALIZER",
            target=f"{pg_container_name}/{database_name}",
            details={"error": output[:300]},
            status="ERROR",
        )
        raise DockerEngineError(f"DDL serializer injection failed: {output}")

    catalog.log_change(
        org_acronym=acr,
        module="DB",
        action="ENABLE_DDL_SERIALIZER",
        target=f"{pg_container_name}/{database_name}",
        details={"trigger": "vecture_ddl_serialize_trg", "event": "ddl_command_start"},
        status="SUCCESS",
    )
    return {
        "container": pg_container_name,
        "database": database_name,
        "trigger": "vecture_ddl_serialize_trg",
    }


def toggle_tcp_stream(
    catalog: VectureCatalog,
    engine: DockerEngine,
    org_acronym: str | None,
    ambassador_container: str,
    target_service: str,
    port: int,
    enable: bool,
) -> dict[str, Any]:
    """Enable or disable a dynamic Nginx stream route inside an ambassador container."""
    amb = ambassador_container.strip().lower()
    tgt = target_service.strip().lower()
    if not _CONTAINER_NAME_RE.match(amb):
        raise ValueError(f"Invalid ambassador container name: '{ambassador_container}'.")
    if not _CONTAINER_NAME_RE.match(tgt):
        raise ValueError(f"Invalid target service name: '{target_service}'.")

    ok, msg = validate_port(port)
    if not ok:
        raise ValueError(msg)

    if engine.get_container(amb) is None:
        raise DockerEngineError(f"Ambassador container '{amb}' was not found.")

    conf_path = f"/etc/nginx/streams.d/{tgt}_{port}.conf"
    if enable:
        conf_body = (
            f"server {{\n"
            f"    listen {port};\n"
            f"    proxy_pass {tgt}:{port};\n"
            f"}}\n"
        )
        script = (
            'mkdir -p /etc/nginx/streams.d && '
            'printf "%s" "$STREAM_CONF" > "$STREAM_FILE" && '
            '(nginx -t && nginx -s reload || { rm -f "$STREAM_FILE"; exit 1; })'
        )
        exec_env = {"STREAM_FILE": conf_path, "STREAM_CONF": conf_body}
    else:
        script = 'rm -f "$STREAM_FILE" && nginx -t && nginx -s reload'
        exec_env = {"STREAM_FILE": conf_path}

    exit_code, output = engine.exec_in_container(
        amb,
        ["sh", "-c", script],
        environment=exec_env,
    )
    if exit_code != 0:
        catalog.log_change(
            org_acronym=org_acronym,
            module="STREAM",
            action="TOGGLE_TCP_STREAM",
            target=f"{amb}:{port}",
            details={"target_service": tgt, "enabled": enable, "error": output[:300]},
            status="ERROR",
        )
        raise DockerEngineError(f"Nginx stream reload failed: {output}")

    catalog.set_tcp_exposure(amb, tgt, port, enable)
    catalog.log_change(
        org_acronym=org_acronym,
        module="STREAM",
        action="TOGGLE_TCP_STREAM",
        target=f"{amb}:{port}",
        details={"target_service": tgt, "port": port, "enabled": enable, "conf": conf_path},
        status="SUCCESS",
    )
    return {
        "ambassador_container": amb,
        "target_service": tgt,
        "port": port,
        "enabled": enable,
        "conf_path": conf_path,
    }


def list_cdv_engines_status(engine: DockerEngine, org_acronym: str) -> list[dict[str, str]]:
    """Inspect Core Data Vault engine containers (PostgreSQL, MariaDB, MongoDB, Valkey, Rclone)."""
    acr = org_acronym.strip().lower()
    expected = [
        ("pgs", "PostgreSQL", "5432"),
        ("mdb", "MariaDB", "3306"),
        ("mng", "MongoDB", "27017"),
        ("vlk", "Valkey", "6379"),
        ("rcl", "Rclone", "5572"),
        ("amb", "CDV Ambassador", "nginx"),
    ]
    rows: list[dict[str, str]] = []
    for code, label, default_port in expected:
        cname = f"{acr}-cdv-{code}"
        c = engine.get_container(cname)
        rows.append(
            {
                "container": cname,
                "service": label,
                "default_port": default_port,
                "status": getattr(c, "status", "missing") if c is not None else "missing",
            }
        )
    return rows


def run_databases_menu(
    console: Console,
    catalog: VectureCatalog,
    engine: DockerEngine,
) -> None:
    """Interactive submenu for CDV database provisioning, DDL triggers, and TCP streams."""
    while True:
        db_acronyms = [
            ("CDV", t("acr_desc.CDV")),
            ("pgs", t("acr_desc.pgs")),
            ("mdb", t("acr_desc.mdb")),
            ("mng", t("acr_desc.mng")),
            ("vlk", t("acr_desc.vlk")),
            ("rcl", t("acr_desc.rcl")),
            ("DDL", t("acr_desc.DDL")),
            ("TCP", t("acr_desc.TCP")),
        ]
        clear_screen(console, t("db.section"))
        menu_items = [
            ("status", t("db.menu.status")),
            ("pg_role", t("db.menu.pg_role")),
            ("mdb_user", t("db.menu.mdb_user")),
            ("mng_user", t("db.menu.mng_user")),
            ("ddl", t("db.menu.ddl")),
            ("toggle_stream", t("db.menu.toggle_stream")),
            ("list_streams", t("db.menu.list_streams")),
        ]
        labels = dict(menu_items)
        choices = [Choice(title=lbl, value=val) for val, lbl in menu_items]
        choices.append(Choice(title=t("common.back_to_main"), value="back"))

        action = select_with_footer(
            t("db.section"),
            choices=choices,
            acronyms=db_acronyms,
        )
        if not action or action == "back":
            return

        clear_screen(console, t("db.section_action", action=labels.get(action, action)))

        try:
            if action == "status":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("db.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("db.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                rows = list_cdv_engines_status(engine, org)
                table = new_table(t("db.table.cdv_title", org=org))
                table.add_column(t("db.col.container"), style="cyan")
                table.add_column(t("db.col.engine"))
                table.add_column(t("db.col.port"), justify="right")
                table.add_column(t("common.col_status"))
                for row in rows:
                    style = "green" if row["status"] == "running" else "red"
                    table.add_row(
                        row["container"],
                        row["service"],
                        row["default_port"],
                        f"[{style}]{row['status']}[/{style}]",
                    )
                console.print(table)

            elif action == "pg_role":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("db.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("db.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                role = questionary.text(t("db.prompt.role"), style=VECTURE_PROMPT_STYLE).ask()
                if not role:
                    continue
                db_name = questionary.text(t("db.prompt.db_opt"), default="", style=VECTURE_PROMPT_STYLE).ask()
                creds = provision_postgres_role(
                    catalog,
                    engine,
                    org,
                    role,
                    database_name=db_name.strip() or None,
                )
                env_block = "\n".join(f"{k}={v}" for k, v in creds.items())
                console.print(
                    Panel(
                        env_block,
                        title=t("db.panel.env_title"),
                        border_style="green",
                    )
                )

            elif action in ("mdb_user", "mng_user"):
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("db.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("db.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                username = questionary.text(t("db.prompt.username"), style=VECTURE_PROMPT_STYLE).ask()
                if not username:
                    continue
                db_name = questionary.text(t("db.prompt.db"), style=VECTURE_PROMPT_STYLE).ask()
                if not db_name:
                    continue
                creds = (
                    provision_mariadb_user(catalog, engine, org, username, db_name)
                    if action == "mdb_user"
                    else provision_mongo_user(catalog, engine, org, username, db_name)
                )
                env_block = "\n".join(f"{k}={v}" for k, v in creds.items())
                console.print(
                    Panel(
                        env_block,
                        title=t("db.panel.env_title"),
                        border_style="green",
                    )
                )

            elif action == "ddl":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                org = (
                    questionary.select(t("db.prompt.org"), choices=orgs, style=VECTURE_PROMPT_STYLE).ask()
                    if orgs
                    else questionary.text(t("db.prompt.org_acronym"), style=VECTURE_PROMPT_STYLE).ask()
                )
                if not org:
                    continue
                db_name = questionary.text(t("db.prompt.db"), style=VECTURE_PROMPT_STYLE).ask()
                if not db_name:
                    continue
                res = enable_ddl_serializer(catalog, engine, org, db_name)
                table = new_table(t("db.table.ddl_title"))
                table.add_column(t("db.col.container"), style="cyan")
                table.add_column(t("db.col.database"), style="magenta")
                table.add_column(t("db.col.trigger"), style="green")
                table.add_row(res["container"], res["database"], res["trigger"])
                console.print(table)

            elif action == "toggle_stream":
                orgs = [o["acronym"] for o in catalog.list_organizations()]
                none_lbl = t("common.none")
                org = (
                    questionary.select(
                        t("db.prompt.org_opt"),
                        choices=orgs + [none_lbl],
                        style=VECTURE_PROMPT_STYLE,
                    ).ask()
                    if orgs
                    else questionary.text(t("db.prompt.org_acronym_opt"), default="", style=VECTURE_PROMPT_STYLE).ask()
                )
                resolved_org = None if not org or org == none_lbl else org
                default_amb = f"{resolved_org}-cdv-amb" if resolved_org else ""
                amb = questionary.text(t("db.prompt.amb"), default=default_amb, style=VECTURE_PROMPT_STYLE).ask()
                if not amb:
                    continue
                tgt = questionary.text(t("db.prompt.target"), style=VECTURE_PROMPT_STYLE).ask()
                if not tgt:
                    continue
                port_raw = questionary.text(t("db.prompt.port"), style=VECTURE_PROMPT_STYLE).ask()
                if not port_raw:
                    continue
                enable_choice = questionary.select(
                    t("db.prompt.stream_state"),
                    choices=[
                        Choice(title=t("db.prompt.stream_on"), value=True),
                        Choice(title=t("db.prompt.stream_off"), value=False),
                    ],
                    style=VECTURE_PROMPT_STYLE,
                ).ask()
                if enable_choice is None:
                    continue
                res = toggle_tcp_stream(
                    catalog,
                    engine,
                    resolved_org,
                    amb,
                    tgt,
                    int(port_raw),
                    enable=bool(enable_choice),
                )
                state_txt = (
                    f"[bold green]{t('db.state.enabled')}[/bold green]"
                    if res["enabled"]
                    else f"[dim]{t('db.state.disabled')}[/dim]"
                )
                table = new_table(t("db.table.stream_title"))
                table.add_column(t("db.col.ambassador"), style="cyan")
                table.add_column(t("db.col.target"), style="magenta")
                table.add_column(t("db.col.port"), justify="right")
                table.add_column(t("db.col.state"))
                table.add_column(t("db.col.nginx_conf"), style="dim")
                table.add_row(
                    res["ambassador_container"],
                    res["target_service"],
                    str(res["port"]),
                    state_txt,
                    res["conf_path"],
                )
                console.print(table)

            elif action == "list_streams":
                exposures = catalog.list_tcp_exposures()
                if not exposures:
                    console.print(f"[yellow]{t('db.streams_empty')}[/yellow]")
                else:
                    table = new_table(t("db.table.exposures_title"))
                    table.add_column(t("db.col.ambassador"), style="cyan")
                    table.add_column(t("db.col.target"), style="magenta")
                    table.add_column(t("db.col.port"), justify="right")
                    table.add_column(t("db.col.state"))
                    table.add_column(t("db.col.updated_at"), style="dim")
                    for exp in exposures:
                        badge = "[bold yellow]ON[/bold yellow]" if exp["enabled"] else "[dim]OFF[/dim]"
                        table.add_row(
                            exp["ambassador_container"],
                            exp["target_service"],
                            str(exp["port"]),
                            badge,
                            exp["updated_at"],
                        )
                    console.print(table)
        except (DockerEngineError, ValueError) as exc:
            console.print(f"[red]{t('db.error', err=exc)}[/red]")
        wait_back(console, acronyms=db_acronyms)
