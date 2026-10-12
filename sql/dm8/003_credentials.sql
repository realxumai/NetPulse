-- 凭证档案增量脚本。给已经按旧版建过 25 张表的库用。与 V7 §7.5 一致。
-- 空库不要执行本文件。空库的 001_schema.sql 已经带 credential_profiles 和 switches 的 5 个新列。
-- 在业务用户 NETPULSE 下执行。本文件保存为 UTF-8，交给 disql 之前先转成 GBK。
-- 与 002_legacy_fk.sql 的区别：002 只修外键级联行为，本文件新增表和列。
--
-- 已建过的库里 switches 上的 *_encrypted 列不删、不清空。它们降级为解析快照，
-- 引用列为 NULL 时仍表示"直填凭证"（V7 §7.6.6），所以不需要数据迁移。

-- 1. 凭证档案。必须先于 switches 的两个外键建出。
CREATE TABLE credential_profiles (
    id                              BIGINT IDENTITY(1,1) PRIMARY KEY,
    name                            VARCHAR(300) NOT NULL,
    kind                            VARCHAR(10)  NOT NULL,
    vendor                          VARCHAR(50)  NOT NULL,
    description                     VARCHAR(765),
    snmp_version                    VARCHAR(10) DEFAULT 'v2c',   -- v1 / v2c / v3
    snmp_community_encrypted        VARCHAR(255),               -- v3 下必须为空
    snmp_write_community_encrypted  VARCHAR(255),               -- v3 下必须为空
    snmp_v3_user                    VARCHAR(64),
    snmp_auth_protocol              VARCHAR(20),                -- MD5 / SHA。不开放 PySNMP 的 SHA-2，华为不支持
    snmp_auth_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    snmp_priv_protocol              VARCHAR(20),                -- DES / 3DES / AES-128 / AES-192 / AES-256
    snmp_priv_key_encrypted         VARCHAR(255),               -- 至少 8 字符
    ssh_port                        INTEGER DEFAULT 22,
    ssh_username                    VARCHAR(150),
    ssh_password_encrypted          VARCHAR(255),
    enabled                         TINYINT DEFAULT 1,
    revision                        INTEGER DEFAULT 1,
    created_by                      VARCHAR(150),
    updated_by                      VARCHAR(150),
    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_credential_profile_name UNIQUE (name),
    CONSTRAINT ck_credential_profile_kind CHECK (kind IN ('snmp', 'ssh')),
    CONSTRAINT ck_credential_profile_snmp CHECK (
        snmp_priv_protocol IS NULL OR snmp_auth_protocol IS NOT NULL
    )
);
CREATE INDEX ix_credential_profile_kind ON credential_profiles(kind, enabled);

-- 2. switches 的五个新列。两个外键都是 RESTRICT：档案不物理删除。
-- 列宽与 001_schema.sql 里 switches 同名列一致。
ALTER TABLE switches ADD COLUMN snmp_profile_id BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT;
ALTER TABLE switches ADD COLUMN ssh_profile_id BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT;
ALTER TABLE switches ADD COLUMN snmp_profile_revision INTEGER;
ALTER TABLE switches ADD COLUMN ssh_profile_revision INTEGER;
ALTER TABLE switches ADD COLUMN credential_resolved_at TIMESTAMP;

COMMIT;