import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from uuid import uuid4


class DatabaseError(RuntimeError):
    pass


def _existing_file(path, label):
    path = Path(path).expanduser().resolve()
    if not path.is_file() or path.stat().st_size == 0:
        raise DatabaseError(f"{label}不存在、不是普通文件或内容为空")
    return path


def _read_only(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def _integrity_check(connection):
    rows = connection.execute("PRAGMA integrity_check").fetchall()
    if len(rows) != 1 or rows[0][0] != "ok":
        raise DatabaseError("SQLite integrity_check 未通过")


def _new_temporary(directory, prefix):
    descriptor, raw_path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=directory)
    os.close(descriptor)
    return Path(raw_path)


def _backup_to(source, destination):
    temporary = _new_temporary(destination.parent, f".{destination.stem}-")
    try:
        with closing(_read_only(source)) as source_db:
            with closing(sqlite3.connect(temporary)) as target_db:
                source_db.backup(target_db)
                _integrity_check(target_db)
        if os.path.lexists(destination):
            raise DatabaseError("备份目标已存在，未覆盖任何文件")
        os.replace(temporary, destination)
    except sqlite3.Error as exc:
        raise DatabaseError(f"SQLite 备份失败：{exc}") from None
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def backup_database(database, backup_dir=None):
    source = _existing_file(database, "源数据库")
    directory = Path(backup_dir) if backup_dir is not None else source.parent / "backups"
    directory = directory.expanduser().resolve()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseError(f"无法创建备份目录：{exc}") from None
    if not directory.is_dir():
        raise DatabaseError("备份路径不是目录")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"{source.stem}-{timestamp}-{uuid4().hex}.sqlite3"
    try:
        _backup_to(source, destination)
    except OSError as exc:
        raise DatabaseError(f"无法写入备份：{exc}") from None
    return destination


def prepare_database(database, schema_version, backup_dir=None):
    path = Path(database).expanduser().resolve()
    if not path.exists() or path.stat().st_size == 0:
        return None
    if not path.is_file():
        raise DatabaseError("数据库路径不是普通文件")
    try:
        with closing(_read_only(path)) as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.Error as exc:
        raise DatabaseError(f"无法读取数据库版本：{exc}") from None
    if version > schema_version:
        raise DatabaseError("数据库版本高于当前程序支持的版本")
    if version == schema_version:
        return None
    return backup_database(path, backup_dir)


def restore_database(backup, output):
    source = _existing_file(backup, "备份文件")
    destination = Path(output).expanduser().resolve()
    if os.path.lexists(destination):
        raise DatabaseError("恢复输出已存在；请选择全新的文件路径")
    if source == destination:
        raise DatabaseError("恢复输出不能与备份文件相同")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseError(f"无法创建恢复目录：{exc}") from None
    temporary = _new_temporary(destination.parent, f".{destination.stem}-restore-")
    try:
        with closing(_read_only(source)) as source_db:
            _integrity_check(source_db)
            with closing(sqlite3.connect(temporary)) as target_db:
                source_db.backup(target_db)
                _integrity_check(target_db)
        os.link(temporary, destination)
        return destination
    except FileExistsError:
        raise DatabaseError("恢复输出已存在；未覆盖任何文件") from None
    except sqlite3.Error as exc:
        raise DatabaseError(f"SQLite 恢复失败：{exc}") from None
    except OSError as exc:
        raise DatabaseError(f"无法发布恢复文件：{exc}") from None
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def build_parser():
    parser = argparse.ArgumentParser(prog="python -B -m scripts.phase2.database")
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="使用 SQLite backup API 创建一致性备份")
    backup.add_argument("--database", type=Path, required=True)
    backup.add_argument("--backup-dir", type=Path)
    restore = commands.add_parser("restore", help="恢复到不存在的新文件")
    restore.add_argument("--backup", type=Path, required=True)
    restore.add_argument("--output", type=Path, required=True)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "backup":
            result = backup_database(args.database, args.backup_dir)
            print(f"备份完成：{result}")
        else:
            result = restore_database(args.backup, args.output)
            print(f"恢复完成：{result}")
    except (DatabaseError, OSError, ValueError) as exc:
        print(f"数据库操作失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
