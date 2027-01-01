"""Edge paths for skills management and settings storage/encryption."""

import json
import os
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from core import settings, skills


@pytest.fixture()
def skills_root(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    root.mkdir()
    monkeypatch.setattr(skills, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(skills, "SKILLS_ROOT", Path("skills"))
    monkeypatch.setattr(skills, "SKILLS_ROOT_TEXT", str(root.resolve()))
    return root


def test_skill_dir_frontmatter_and_description(skills_root, monkeypatch):
    with pytest.raises(ValueError, match="Invalid skill name"):
        skills.skill_dir("!!!")
    assert skills.skill_dir("My Skill") == skills_root / "my-skill"
    assert skills.skill_path("Demo") == skills_root / "demo" / "SKILL.md"
    monkeypatch.setattr(
        skills, "normalized_path_under", lambda *a, **k: skills_root / "nested" / "x"
    )
    with pytest.raises(ValueError, match="outside the allowed folder"):
        skills.skill_dir("demo")

    meta, body = skills.parse_skill_frontmatter("plain text\n\nbody\n")
    assert meta == {} and body == "plain text\n\nbody"
    assert skills.parse_skill_frontmatter("---\nname: x") == ({}, "---\nname: x")
    content = (
        "---\r\n"
        "# comment\r\n"
        "name: Demo\r\n"
        "description: >\r\n"
        "  line one\r\n"
        "  line two\r\n"
        "license: 'MIT'\r\n"
        "ignored line\r\n"
        "\r\n"
        "---\r\n"
        "Body\r\n"
    )
    meta, body = skills.parse_skill_frontmatter(content)
    assert meta == {
        "name": "Demo",
        "description": "line one line two",
        "license": "MIT",
    }
    assert body == "Body"

    assert skills.skill_description(
        "---\nname: x\n---\n# Heading\n\n- bullet text\n"
    ) == ("bullet text")
    assert skills.skill_description("# only heading\n") == ""
    assert skills.skill_description("---\ndescription: Explicit\n---\nBody") == (
        "Explicit"
    )


def test_skill_files_and_listing(skills_root, monkeypatch):
    demo = skills_root / "demo"
    (demo / "scripts").mkdir(parents=True)
    (demo / "references").mkdir()
    (demo / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use for tests\n---\nBody", encoding="utf-8"
    )
    (demo / "scripts" / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (demo / "scripts" / "nested").mkdir()
    (demo / "scripts" / "nested" / "app.py").write_text("print(1)\n", encoding="utf-8")
    (demo / "scripts" / ".hidden").write_text("x", encoding="utf-8")
    (demo / "references" / "readme.md").write_text("doc", encoding="utf-8")
    (skills_root / ".hidden").mkdir()
    (skills_root / "no-file").mkdir()
    broken = skills_root / "broken"
    broken.mkdir()
    (broken / "SKILL.md").write_text("x", encoding="utf-8")

    files = skills.skill_files(demo)
    assert files == ["scripts/nested/app.py", "scripts/run.sh", "references/readme.md"]

    original_info = skills.skill_info

    def info(directory):
        if directory.name == "broken":
            raise OSError("cannot read")
        return original_info(directory)

    monkeypatch.setattr(skills, "skill_info", info)
    listed = skills.list_skills()
    assert [item["name"] for item in listed] == ["demo"]
    assert listed[0]["description"] == "Use for tests"

    monkeypatch.setattr(skills, "PROJECT_ROOT", skills_root.parent / "missing")
    assert skills.list_skills() == []

    monkeypatch.setattr(skills, "PROJECT_ROOT", skills_root.parent)
    monkeypatch.setattr(skills, "skill_info", original_info)
    info = skills.read_skill("demo")
    assert info["content"].startswith("---")
    assert info["files"] == files
    with pytest.raises(FileNotFoundError, match="Skill not found"):
        skills.read_skill("missing")


def test_skill_document_and_resource_limits(skills_root, monkeypatch):
    with pytest.raises(ValueError, match="description must be text"):
        skills._description_text(["bad"])
    with pytest.raises(ValueError, match="needs a description"):
        skills.skill_document("demo", "", "---\nname: demo\n---\n# heading\n")
    with pytest.raises(ValueError, match="content is empty"):
        skills.skill_document("demo", "A description", "---\nname: x\n---\n  ")

    document = skills.skill_document(
        "demo",
        'A "quoted" description',
        '---\nname: old\ndescription: old\nlicense: "MIT License"\nallowed-tools: >\n  read\n  write\n---\nBody text',
    )
    assert "description: \"A 'quoted' description\"" in document
    assert "name: demo" in document
    assert 'license: "MIT License"' in document
    assert 'allowed-tools: "read write"' in document
    assert document.endswith("Body text\n")
    preserved = skills.skill_document(
        "demo", None, "---\nname: old\ndescription: Kept\n---\nBody"
    )
    assert 'description: "Kept"' in preserved

    with pytest.raises(ValueError, match="must be text"):
        skills._skill_resource_target(skills_root / "demo", "scripts/a.py", 5)
    monkeypatch.setattr(skills, "TOOL_MAX_WRITE_BYTES", 2)
    with pytest.raises(ValueError, match="larger than allowed"):
        skills._skill_resource_target(skills_root / "demo", "scripts/a.py", "abcd")
    monkeypatch.setattr(skills, "TOOL_MAX_WRITE_BYTES", 100000)
    with pytest.raises(ValueError, match="must live in scripts"):
        skills._skill_resource_target(skills_root / "demo", "other/a.py", "x")
    with pytest.raises(ValueError, match="must live in scripts"):
        skills._skill_resource_target(skills_root / "demo", "scripts/../x", "x")
    outside = skills_root.parent / "outside"
    with pytest.raises(PermissionError, match="outside the allowed folder"):
        skills._skill_resource_target(outside, "scripts/a.py", "x")

    normalized = skills._write_skill_file(
        skills_root / "demo", "scripts/run.sh", "#!/bin/sh\n"
    )
    assert normalized == "scripts/run.sh"
    assert (skills_root / "demo" / "scripts" / "run.sh").stat().st_mode & 0o111


def test_save_skill_validation_and_resources(skills_root, monkeypatch):
    with pytest.raises(ValueError, match="description must be text"):
        skills.save_skill("demo", description=5, content="Body")
    with pytest.raises(ValueError, match="content is empty"):
        skills.save_skill("demo", description="desc", content="  ")
    monkeypatch.setattr(skills, "TOOL_MAX_WRITE_BYTES", 2)
    with pytest.raises(ValueError, match="larger than allowed"):
        skills.save_skill("demo", description="desc", content="Body text")
    monkeypatch.setattr(skills, "TOOL_MAX_WRITE_BYTES", 100000)
    with pytest.raises(ValueError, match="must be an object"):
        skills.save_skill("demo", description="desc", content="Body", files="{bad json")
    with pytest.raises(ValueError, match="must be an object"):
        skills.save_skill("demo", description="desc", content="Body", files="[1]")

    saved = skills.save_skill(
        "Demo",
        description="Use this demo skill",
        content="# Demo\nDo the thing",
        files='{"scripts/run.sh": "#!/bin/sh\\n", "references/doc.md": "Doc"}',
    )
    assert saved["name"] == "demo"
    assert saved["description"] == "Use this demo skill"
    assert saved["written"] == ["scripts/run.sh", "references/doc.md"]
    skill_file = skills_root / "demo" / "SKILL.md"
    assert skill_file.is_file()
    script = skills_root / "demo" / "scripts" / "run.sh"
    assert script.is_file()
    assert script.stat().st_mode & 0o111
    assert (skills_root / "demo" / "references" / "doc.md").read_text() == "Doc"

    monkeypatch.setattr(skills, "SKILLS_ROOT_TEXT", str(skills_root.parent / "other"))
    with pytest.raises(PermissionError, match="outside the allowed folder"):
        skills.save_skill("Other", description="desc", content="Body")


def test_skills_prompt_catalog_and_selected(skills_root, monkeypatch):
    monkeypatch.setattr(skills, "list_skills", lambda: [])
    assert skills.skills_prompt({"skills": []}) == ""

    monkeypatch.setattr(
        skills,
        "list_skills",
        lambda: [
            {"name": "one", "description": "First skill"},
            {"name": "two", "description": ""},
        ],
    )
    catalogue = skills.skills_prompt({"skills": "not-a-list"})
    assert "- `one`: First skill" in catalogue
    assert "- `two`: No description" in catalogue
    assert "Guidance from" not in catalogue

    def read_skill(name):
        if name == "bad":
            raise OSError("missing")
        files = ["scripts/run.sh"] if name == "one" else []
        return {"name": name, "content": " Body \n", "files": files}

    monkeypatch.setattr(skills, "read_skill", read_skill)
    prompt = skills.skills_prompt({"skills": ["one", "bad", "two"]})
    assert "### Skill: one\nBody" in prompt
    assert "Skill resources (read only when needed): scripts/run.sh" in prompt
    assert "### Skill: two\nBody" in prompt
    assert "Guidance from the selected Skills" in prompt


def test_settings_fernet_and_secret_encryption(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_KEY_FILE", tmp_path / "key")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.delenv("AI_WEB_SETTINGS_KEY", raising=False)

    fernet = settings._settings_fernet()
    key = settings.SETTINGS_KEY_FILE.read_bytes().strip()
    assert len(key) == 44
    assert settings._settings_fernet() is not None
    assert settings._decrypt_secret("", fernet) == ("", False)
    assert settings._decrypt_secret("plain", fernet) == ("plain", True)
    encrypted = settings.ENCRYPTED_SECRET_PREFIX + fernet.encrypt(b"secret").decode()
    assert settings._decrypt_secret(encrypted, fernet) == ("secret", False)
    assert settings._decrypt_secret(
        settings.ENCRYPTED_SECRET_PREFIX + "not-a-token", fernet
    ) == ("", False)

    bad_key = tmp_path / "bad-key"
    bad_key.write_text("short", encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_KEY_FILE", bad_key)
    with pytest.raises(ValueError, match="encryption key is invalid"):
        settings._settings_fernet()

    configured = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("AI_WEB_SETTINGS_KEY", configured)
    assert settings._settings_fernet() is not None

    monkeypatch.delenv("AI_WEB_SETTINGS_KEY", raising=False)
    write_key = tmp_path / "write-key"
    monkeypatch.setattr(settings, "SETTINGS_KEY_FILE", write_key)
    real_fdopen = os.fdopen

    def failing_fdopen(*args, **kwargs):
        handle = real_fdopen(*args, **kwargs)

        class Broken:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                handle.close()
                raise OSError("disk full")

            def write(self, data):
                raise OSError("disk full")

        return Broken()

    monkeypatch.setattr(settings.os, "fdopen", failing_fdopen)
    with pytest.raises(OSError):
        settings._settings_fernet()
    assert not write_key.exists()
    monkeypatch.setattr(settings.os, "fdopen", real_fdopen)

    plain = {
        "discord_token": "discord-plain",
        "api_keys": {"openai": "sk-plain", "anthropic": encrypted},
        "custom_api_keys": {"EXTRA_KEY": "extra-plain"},
        "connectors": {"github": {"token": "connector-plain", "enabled": True}},
        "mcp_servers": {
            "srv": {
                "env": {"TOKEN": "env-plain", "KEEP": encrypted},
                "headers": {"Authorization": "Bearer header-plain"},
                "command": "command-plain",
                "args": ["arg-plain", encrypted, 5],
            },
            "bad": "not-a-dict",
        },
    }
    encrypted_settings = json.loads(json.dumps(plain))
    settings._encrypt_persisted_secrets(encrypted_settings, fernet)
    assert encrypted_settings["discord_token"].startswith(
        settings.ENCRYPTED_SECRET_PREFIX
    )
    assert encrypted_settings["api_keys"]["openai"].startswith(
        settings.ENCRYPTED_SECRET_PREFIX
    )
    assert encrypted_settings["api_keys"]["anthropic"] == encrypted
    assert encrypted_settings["custom_api_keys"]["EXTRA_KEY"].startswith(
        settings.ENCRYPTED_SECRET_PREFIX
    )
    assert encrypted_settings["connectors"]["github"]["token"].startswith(
        settings.ENCRYPTED_SECRET_PREFIX
    )
    server = encrypted_settings["mcp_servers"]["srv"]
    assert server["env"]["TOKEN"].startswith(settings.ENCRYPTED_SECRET_PREFIX)
    assert server["headers"]["Authorization"].startswith(
        settings.ENCRYPTED_SECRET_PREFIX
    )
    assert server["command"].startswith(settings.ENCRYPTED_SECRET_PREFIX)
    assert server["args"][0].startswith(settings.ENCRYPTED_SECRET_PREFIX)
    assert server["args"][1] == encrypted

    decrypted = json.loads(json.dumps(encrypted_settings))
    changed = settings._decrypt_persisted_secrets(decrypted, fernet)
    assert changed is False
    assert decrypted["discord_token"] == "discord-plain"
    assert decrypted["api_keys"]["openai"] == "sk-plain"
    assert decrypted["custom_api_keys"]["EXTRA_KEY"] == "extra-plain"
    assert decrypted["connectors"]["github"]["token"] == "connector-plain"
    server = decrypted["mcp_servers"]["srv"]
    assert server["env"]["TOKEN"] == "env-plain"
    assert server["headers"]["Authorization"] == "Bearer header-plain"
    assert server["command"] == "command-plain"
    assert server["args"] == ["arg-plain", "secret", "5"]

    changed = settings._decrypt_persisted_secrets(json.loads(json.dumps(plain)), fernet)
    assert changed is True


def test_settings_normalizers_and_discord_access(monkeypatch):
    assert settings.normalize_machine_access_allowlist("bad") == []
    paths = settings.normalize_machine_access_allowlist(
        ["  ", "/tmp/a", "/tmp/a", "bad\x00"]
    )
    assert len(paths) == 1
    monkeypatch.setattr(settings, "MACHINE_ACCESS_ALLOWLIST_LIMIT", 1)
    assert len(settings.normalize_machine_access_allowlist(["/tmp/a", "/tmp/b"])) == 1
    monkeypatch.setattr(settings, "MACHINE_ACCESS_ALLOWLIST_LIMIT", 32)

    assert settings.normalize_tool_timeouts("bad") == {}
    cleaned = settings.normalize_tool_timeouts(
        {
            "Bad Name": 30,
            "read_file": "not-a-number",
            "write_file": float("nan"),
            "run_command": "120.5",
            "list_files": -5,
        }
    )
    assert set(cleaned) == {"run_command", "list_files"}

    assert settings.normalize_visible_models("bad") == {}
    models = settings.normalize_visible_models(
        {"openai": [" m1 ", "m1", "", "m2"], "anthropic": [], "bad": ["x"]}
    )
    assert models == {"openai": ["m1", "m2"], "anthropic": []}
    monkeypatch.setattr(settings, "VISIBLE_MODELS_LIMIT", 1)
    assert settings.normalize_visible_models({"openai": ["a", "b"]}) == {
        "openai": ["a"]
    }
    monkeypatch.setattr(settings, "VISIBLE_MODELS_LIMIT", 300)

    assert settings.normalize_visible_providers("bad") == []
    assert settings.normalize_visible_providers(["bogus", "openai"]) == ["openai"]

    ids, invalid = settings.parse_discord_ids("123, 123;bad 456")
    assert ids == ["123", "456"]
    assert invalid == ["bad"]
    assert settings.parse_discord_ids(["1", "2"], limit=1) == (["1"], [])
    assert settings.normalize_discord_ids(5) == []
    assert settings.discord_access_allowed({}, "1", "2") is True
    assert (
        settings.discord_access_allowed({"discord_allowed_channels": "10"}, "11", "2")
        is False
    )
    assert (
        settings.discord_access_allowed({"discord_allowed_users": "20"}, "10", "21")
        is False
    )


def test_load_and_save_settings_paths(tmp_path, monkeypatch):
    settings_file = tmp_path / "settings.json"
    key_file = tmp_path / "key"
    monkeypatch.setattr(settings, "SETTINGS_FILE", settings_file)
    monkeypatch.setattr(settings, "SETTINGS_KEY_FILE", key_file)
    monkeypatch.setenv("AI_WEB_SETTINGS_KEY", Fernet.generate_key().decode("ascii"))
    copied = []
    original_save = settings.save_settings
    monkeypatch.setattr(settings, "forget_model_names", lambda: copied.append(True))
    monkeypatch.setattr(settings, "load_settings", settings.load_settings)

    defaults = settings.load_settings()
    assert defaults["provider"] in {"openai", "anthropic", "gemini", "groq", "hf", "or"}

    settings_file.write_text("{bad json", encoding="utf-8")
    corrupt = settings.load_settings()
    assert corrupt["agent_name"] == "Mux"

    settings_file.write_text(
        json.dumps(
            {
                "api_key": "legacy-key",
                "provider": "openai",
                "tool_approval_policies": "not-a-dict",
                "mcp_servers": {"Bad": {}},
            }
        ),
        encoding="utf-8",
    )
    migrated = settings.load_settings()
    assert migrated["api_keys"]["openai"] == "legacy-key"
    assert "api_key" not in migrated
    assert migrated["tool_approval_policies"] == {}
    assert migrated["mcp_servers"] == {}

    settings_file.write_text(
        json.dumps(
            {
                "provider": "openai",
                "tool_approval_policies": {
                    "read_file": "always",
                    "write_file": "sometimes",
                    "run_command": "never",
                    5: "always",
                },
            }
        ),
        encoding="utf-8",
    )
    policies = settings.load_settings()["tool_approval_policies"]
    assert policies == {
        "read_file": "always",
        "run_command": "never",
        "5": "always",
    }

    settings_file.write_text(
        json.dumps({"provider": "openai", "api_key": "legacy-key"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        settings, "save_settings", lambda data: (_ for _ in ()).throw(OSError("disk"))
    )
    assert settings.load_settings()["api_keys"]["openai"] == "legacy-key"
    monkeypatch.setattr(settings, "save_settings", original_save)

    saved = settings.load_settings()
    settings.save_settings(saved)
    assert copied
    assert settings_file.exists()
    assert "enc:v1:" in settings_file.read_text(encoding="utf-8")

    real_replace = os.replace

    def failing_replace(*args):
        raise OSError("disk full")

    monkeypatch.setattr(settings.os, "replace", failing_replace)
    with pytest.raises(OSError):
        settings.save_settings(saved)
    assert list(tmp_path.glob(".settings.json.*.tmp")) == []
    monkeypatch.setattr(settings.os, "replace", real_replace)


def test_secret_values_collects_sources(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_WEB_SETTINGS_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "SETTINGS_KEY_FILE", tmp_path / "key")
    monkeypatch.setattr(settings, "forget_model_names", lambda: None)
    monkeypatch.setenv("AI_WEB_WEBHOOK_SECRET_FOR_TEST", "env-secret-value")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "discord-token-value")
    settings.save_settings(
        {
            **settings.DEFAULT_SETTINGS,
            "api_keys": {"openai": "provider-key"},
            "custom_api_keys": {"EXTRA_KEY": "custom-key"},
            "connectors": {"github": {"token": "connector-token", "enabled": True}},
            "discord_token": "stored-discord-token",
        }
    )
    values = settings.secret_values(["extra-secret", "", None])
    for expected in (
        "provider-key",
        "custom-key",
        "connector-token",
        "stored-discord-token",
        "extra-secret",
        "env-secret-value",
    ):
        assert expected in values
