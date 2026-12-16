"""Portable database schema. File bytes remain outside the database."""
import uuid
from datetime import datetime, timezone
from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


class Base(DeclarativeBase):
    pass


class Dataset(Base):
    __tablename__ = 'datasets'
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(500))
    subtitle: Mapped[str] = mapped_column(Text, default='')
    description: Mapped[str] = mapped_column(Text, default='')
    overview_markdown: Mapped[str] = mapped_column(Text, default='')
    category: Mapped[str] = mapped_column(String(200), default='Uncategorized', index=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default='metadata_only', index=True)
    source_url: Mapped[str] = mapped_column(Text, default='')
    license: Mapped[str] = mapped_column(Text, default='')
    owner: Mapped[str] = mapped_column(String(200), default='')
    version: Mapped[str] = mapped_column(String(50), default='0')
    created_at: Mapped[str] = mapped_column(String(50), default=now)
    updated_at: Mapped[str] = mapped_column(String(50), default=now)
    file_count: Mapped[int] = mapped_column(BigInteger, default=0)
    total_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    featured: Mapped[bool] = mapped_column(Boolean, default=False)
    source_path: Mapped[str] = mapped_column(Text, default='')
    extra: Mapped[dict] = mapped_column('metadata', JSON, default=dict)


class File(Base):
    __tablename__ = 'files'
    __table_args__ = (UniqueConstraint('dataset_id', 'path'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'), index=True)
    path: Mapped[str] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media_type: Mapped[str] = mapped_column(String(200), default='application/octet-stream')
    modified_at: Mapped[str] = mapped_column(String(50), default=now)


class Upload(Base):
    __tablename__ = 'uploads'
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'), index=True)
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    offset: Mapped[int] = mapped_column(BigInteger, default=0)
    file_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(50), default=now)


class Version(Base):
    __tablename__ = 'versions'
    __table_args__ = (UniqueConstraint('dataset_id', 'version'),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'), index=True)
    version: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[str] = mapped_column(String(50), default=now)
    file_count: Mapped[int] = mapped_column(BigInteger)
    total_bytes: Mapped[int] = mapped_column(BigInteger)
    message: Mapped[str] = mapped_column(Text, default='')
    snapshot: Mapped[dict] = mapped_column(JSON)


class VersionFile(Base):
    __tablename__ = 'version_files'
    version_id: Mapped[str] = mapped_column(ForeignKey('versions.id'), primary_key=True)
    file_id: Mapped[str] = mapped_column(ForeignKey('files.id'), primary_key=True)


class ApiToken(Base):
    """Persisted access token. Only the SHA-256 digest and a display prefix are stored."""
    __tablename__ = 'api_tokens'
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    owner: Mapped[str] = mapped_column(String(200), default='')
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(32), default='')
    scopes: Mapped[list] = mapped_column(JSON, default=lambda: ['read'])
    created_at: Mapped[str] = mapped_column(String(50), default=now)
    revoked_at: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_used_at: Mapped[str | None] = mapped_column(String(50), nullable=True)


class AuditLog(Base):
    """Append-only record of uploads, downloads and other authenticated actions."""
    __tablename__ = 'audit_logs'
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    occurred_at: Mapped[str] = mapped_column(String(50), default=now, index=True)
    token_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(200), default='')
    action: Mapped[str] = mapped_column(String(80), index=True)
    dataset_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    file_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    upload_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    client_ip: Mapped[str] = mapped_column(String(100), default='')
    user_agent: Mapped[str] = mapped_column(String(512), default='')
    request_id: Mapped[str] = mapped_column(String(80), default='')
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


def database(url):
    engine = create_engine(url, connect_args={'check_same_thread': False, 'timeout': 30} if url.startswith('sqlite') else {}, pool_pre_ping=True)
    if url.startswith('sqlite'):
        @event.listens_for(engine, 'connect')
        def sqlite_connect(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA journal_mode=WAL')
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)
