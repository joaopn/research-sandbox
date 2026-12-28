"""paths — where RS keeps its own files on this machine.

Stdlib only, and it imports nothing from RS, so every module can use it. Three
settings (.env, or the environment) decide every location:

  RS_DATA      required: the data folder, what RS writes and must not lose
  RS_CACHE     what RS can make again; `cache/` in the data folder when unset
  RS_DATASETS  the folders the browser may share with projects; `datasets/` in
               the data folder when unset

Each location is a function that reads the settings when it is called, never
when a module is imported: changing the environment moves everything at once.
Nothing here creates a folder; whoever writes a file makes the folder it is in.

  <RS_DATA>/node/          this machine's own settings and records
  <RS_DATA>/projects/      one folder per project, as the web UI may read it
  <RS_DATA>/project-keys/  the projects' secrets, never mounted into the web UI
  <RS_DATA>/services/      RS's records and keys of each shared service
  <RS_DATA>/backups/       the encrypted backups
  <RS_CACHE>/              downloads/, registry/, gateway/, run/, logs/, locks/
"""

from __future__ import annotations

import os
from pathlib import Path


class LocationError(Exception):
    """A setting that names no usable folder. The text names the setting and
    .env, so it is for the command line, which checks the settings (`check`)
    before any command runs."""


def _folder(setting: str) -> "Path | None":
    """The folder a setting names, or None when it is unset or empty. ${HOME}
    and other variables in it are expanded, as docker compose does."""
    value = os.environ.get(setting, "")
    if not value:
        return None
    folder = os.path.expandvars(value)
    if not os.path.isabs(folder):
        raise LocationError(f"{setting} must be an absolute path (got {value!r}); "
                            "set it in .env")
    return Path(folder)


def data_root() -> Path:
    folder = _folder("RS_DATA")
    if folder is None:
        raise LocationError(
            "RS_DATA is not set. It names the folder RS keeps its data in, and it "
            "has no default: set it in .env to an absolute path, for example "
            "RS_DATA=${HOME}/.research-sandbox")
    return folder


def cache_root() -> Path:
    return _folder("RS_CACHE") or data_root() / "cache"


def datasets_root() -> Path:
    return _folder("RS_DATASETS") or data_root() / "datasets"


def check() -> None:
    """Raise LocationError when one of the three settings cannot be used."""
    data_root()
    cache_root()
    datasets_root()


# --- node/: this machine's own ------------------------------------------------

def node_dir() -> Path:
    return data_root() / "node"


def host_settings_file() -> Path:
    return node_dir() / "settings.json"


def model_defaults_file() -> Path:
    return node_dir() / "model-defaults.json"


def skill_defaults_file() -> Path:
    return node_dir() / "skill-defaults.json"


def box_registry_file() -> Path:
    return node_dir() / "box-registry.json"


def workflow_registry_file() -> Path:
    return node_dir() / "workflow-registry.json"


def styles_dir() -> Path:
    return node_dir() / "styles"


def skills_dir() -> Path:
    return node_dir() / "skills"


def versions_local_file() -> Path:
    """The local version pins, over the tracked versions.env of the checkout."""
    return node_dir() / "versions.local.env"


def pulled_version_file() -> Path:
    """The version of the images the last start pulled (rscore.pull_image_set)."""
    return node_dir() / "pulled-version"


def broker_passwd_file() -> Path:
    return node_dir() / "broker-passwd.json"


def broker_audit_file() -> Path:
    return node_dir() / "broker-audit.log"


def webui_tls_record_file() -> Path:
    return node_dir() / "webui-tls-provider"


def old_egress_lists_dir() -> Path:
    """Allowlist files of an earlier version (rscore removes them by name)."""
    return node_dir() / "egress"


# --- projects/ and project-keys/ ----------------------------------------------

def projects_dir() -> Path:
    return data_root() / "projects"


def container_record_file(project: str) -> Path:
    """What RS builds a project's container from. Beside its workspace, never in
    it: the project's agent must not be able to write it."""
    return projects_dir() / project / "container.json"


def project_keys_dir() -> Path:
    return data_root() / "project-keys"


def project_key_dir(project: str) -> Path:
    return project_keys_dir() / project


def ssh_password_file(project: str) -> Path:
    return project_key_dir(project) / "ssh-password"


def box_env_dir(project: str) -> Path:
    """The settings and API keys of a project's boxes, one <box>.env each."""
    return project_key_dir(project) / "box-env"


def project_mcp_file(project: str) -> Path:
    """A project's MCP wiring: its network range, and each consumer's token and
    servers."""
    return project_key_dir(project) / "mcp.json"


def project_mcp_files() -> list[Path]:
    """Every project's wiring file that is there."""
    return sorted(project_keys_dir().glob("*/mcp.json"))


def project_gitea_dir(project: str) -> Path:
    """The Gitea keys of a project's agent and boxes, one <account>.token each."""
    return project_key_dir(project) / "gitea"


def project_gitea_key_file(project: str, account: str) -> Path:
    return project_gitea_dir(project) / f"{account}.token"


def project_gitea_key_files() -> list[Path]:
    """Every project's Gitea keys that are there."""
    return sorted(project_keys_dir().glob("*/gitea/*.token"))


# --- services/ ----------------------------------------------------------------

def services_dir() -> Path:
    return data_root() / "services"


def gitea_dir() -> Path:
    return services_dir() / "gitea"


def gitea_admin_token_file() -> Path:
    return gitea_dir() / "admin.token"


def gitea_operator_token_file() -> Path:
    return gitea_dir() / "operator.token"


def gitea_issue_reader_token_file() -> Path:
    return gitea_dir() / "issue-reader.token"


def gitea_image_reader_token_file() -> Path:
    return gitea_dir() / "image-reader.token"


def gitea_attachments_file() -> Path:
    return gitea_dir() / "attachments.json"


def gitea_mirrors_dir() -> Path:
    return gitea_dir() / "mirrors"


def gitea_active_forks_file() -> Path:
    return gitea_dir() / "active-forks.json"


def gitea_fetch_prefs_file() -> Path:
    return gitea_dir() / "fetch-repos.json"


def gitea_image_dockerfiles_file() -> Path:
    return gitea_dir() / "image-dockerfiles.json"


def gitea_reviewer_choice_file() -> Path:
    return gitea_dir() / "reviewer" / "choice.json"


def gitea_upgrade_record_file() -> Path:
    return gitea_dir() / "gitea-upgrade.json"


def gitea_reviews_dir() -> Path:
    return gitea_dir() / "reviews"


def aldine_dir() -> Path:
    return services_dir() / "aldine"


def aldine_on_file() -> Path:
    return aldine_dir() / "on"


def aldine_env_file() -> Path:
    return aldine_dir() / "app.env"


def search_dir() -> Path:
    return services_dir() / "search"


def search_on_file() -> Path:
    return search_dir() / "on"


def search_settings_file() -> Path:
    return search_dir() / "settings.json"


def search_vpn_file() -> Path:
    return search_dir() / "vpn.json"


def search_provider_keys_file() -> Path:
    return search_dir() / "provider-keys.json"


def accounts_dir() -> Path:
    return search_dir() / "accounts"


def accounts_file() -> Path:
    return accounts_dir() / "accounts.json"


def mcp_dir() -> Path:
    return services_dir() / "mcp"


def mcp_servers_file() -> Path:
    return mcp_dir() / "servers.json"


def mcp_run_env_dir() -> Path:
    return mcp_dir() / "run"


# Where RS made what a container writes, when that is a folder (places.py): one
# small file per item, with the services' records, or, for a project's inner
# Docker, beside that project's workspace.

INNER_DOCKER_PREFIX = "rs-docker-"          # its item: this and the project's name


def item_record_file(item: str) -> Path:
    if item.startswith(INNER_DOCKER_PREFIX):
        return projects_dir() / item[len(INNER_DOCKER_PREFIX):] / "inner-docker.json"
    return services_dir() / "places" / f"{item}.json"


def recorded_items() -> list[str]:
    """The name of each item there is such a file of."""
    return ([f.stem for f in (services_dir() / "places").glob("*.json")]
            + [INNER_DOCKER_PREFIX + f.parent.name
               for f in projects_dir().glob("*/inner-docker.json")])


# --- backups/ and a restore's own files ---------------------------------------
# A restore renames its staged files into the services' folders, so they are
# staged directly in the data folder: one file system.

def backups_dir() -> Path:
    return data_root() / "backups"


def service_restore_record_file() -> Path:
    return data_root() / "service-restore-record.json"


# --- the cache: downloads/ and the box image store ----------------------------
# A download is built beside its folder and renamed into place, so the builds
# and the downloads share downloads/.

def downloads_dir() -> Path:
    return cache_root() / "downloads"


def agent_dist_dir() -> Path:
    return downloads_dir() / "agent-dist"


def editor_dist_dir() -> Path:
    return downloads_dir() / "editor-dist"


def reader_dist_dir() -> Path:
    return downloads_dir() / "reader-dist"


def node_dist_dir() -> Path:
    return downloads_dir() / "node-dist"


def app_dist_dir(name: str) -> Path:
    return downloads_dir() / f"{name}-dist"


def registry_dir() -> Path:
    return cache_root() / "registry"


# --- the cache: what the gateway and the broker write -------------------------

def gateway_dir() -> Path:
    """What the MCP gateway's container mounts, and nothing else."""
    return cache_root() / "gateway"


def run_dir() -> Path:
    """The broker's folder, the one part of the cache the web UI mounts."""
    return cache_root() / "run"


def broker_socket_file() -> Path:
    return run_dir() / "broker.sock"


def start_state_file() -> Path:
    """How RS's last start went (broker.start_state)."""
    return run_dir() / "start-state"


def broker_oplogs_dir() -> Path:
    return run_dir() / "oplogs"


def aldine_tab_record_file() -> Path:
    return run_dir() / "aldine.json"


def broker_code_file() -> Path:
    return cache_root() / "broker.code.json"


def allowlist_pins_file() -> Path:
    return cache_root() / "allowlist-pins.json"


def logs_dir() -> Path:
    return cache_root() / "logs"


def broker_log_file() -> Path:
    return logs_dir() / "broker.log"


def broker_full_oplogs_dir() -> Path:
    return logs_dir() / "oplogs-full"


# --- the cache: locks/ --------------------------------------------------------

def locks_dir() -> Path:
    return cache_root() / "locks"


def start_lock() -> Path:
    return locks_dir() / "start.lock"


def lifecycle_lock() -> Path:
    return locks_dir() / "lifecycle.lock"


def lifecycle_holder_file() -> Path:
    return locks_dir() / "lifecycle.holder"


def lifecycle_locks_dir() -> Path:
    return locks_dir() / "lifecycle-locks"


def build_lock() -> Path:
    return locks_dir() / "build.lock"


def build_locks_dir() -> Path:
    return locks_dir() / "build-locks"


def build_queue_lock() -> Path:
    return locks_dir() / "build-queue.lock"


def create_import_locks_dir() -> Path:
    return locks_dir() / "create-import-locks"


def dev_box_locks_dir() -> Path:
    return locks_dir() / "dev-box-locks"


def review_locks_dir() -> Path:
    return locks_dir() / "review-locks"


def port_lists_lock() -> Path:
    return locks_dir() / "port-lists.lock"


def image_build_net_lock() -> Path:
    return locks_dir() / "image-build-net.lock"


def mcp_servers_lock() -> Path:
    return locks_dir() / "mcp-servers.lock"


def service_backup_lock() -> Path:
    return locks_dir() / "service-backup.lock"


def accounts_lock() -> Path:
    return locks_dir() / "accounts" / "accounts.lock"


def search_settings_lock() -> Path:
    return locks_dir() / "search" / "settings.lock"


def gitea_locks_dir() -> Path:
    return locks_dir() / "dev"


def gitea_lock() -> Path:
    return gitea_locks_dir() / "gitea.lock"


def gitea_issue_reader_lock() -> Path:
    return gitea_locks_dir() / "issue-reader.lock"


def gitea_image_reader_lock() -> Path:
    return gitea_locks_dir() / "image-reader.lock"


def gitea_image_dockerfiles_lock() -> Path:
    return gitea_locks_dir() / "image-dockerfiles.lock"


def gitea_mirror_lock(repo: str) -> Path:
    return gitea_locks_dir() / "mirror-locks" / f"{repo}.lock"


def gitea_image_build_lock(repo: str) -> Path:
    return gitea_locks_dir() / "image-build-locks" / f"{repo}.lock"
