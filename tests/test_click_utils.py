from click_utils import UrlOrPath, PathAutoCleanup, ArchiveDir
import click
from click.testing import CliRunner
import pytest
import urllib.parse
from pathlib import Path
import tempfile



@pytest.fixture
def cmd_url_or_path():
    @click.command()
    @click.argument('source', type=UrlOrPath(exists=False))
    def cmd(source):
        if isinstance(source, urllib.parse.ParseResult):
            click.echo(f"URL:{source.scheme}://{source.netloc}{source.path}")
        else:
            click.echo(f"PATH:{source}")
    return cmd


def test_url_or_path_http_url(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['https://example.com/path/to/file'])
    assert result.exit_code == 0
    assert result.output.strip() == 'URL:https://example.com/path/to/file'


def test_url_or_path_git_ssh_scp_syntax(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['git@github.com:user/repo.git'])
    assert result.exit_code == 0
    assert result.output.strip() == 'URL:git+ssh://git@github.com/user/repo.git'


def test_url_or_path_ssh_url(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['git+ssh://git@github.com/user/repo.git'])
    assert result.exit_code == 0
    assert result.output.strip() == 'URL:git+ssh://git@github.com/user/repo.git'


def test_url_or_path_local_path(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['/tmp/test.txt'])
    assert result.exit_code == 0
    assert result.output.strip() == 'PATH:/tmp/test.txt'


def test_url_or_path_relative_path(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['./test.txt'])
    assert result.exit_code == 0
    assert result.output.strip() == 'PATH:./test.txt'


def test_url_or_path_ftp_url(cmd_url_or_path):
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['ftp://ftp.example.com/file.txt'])
    assert result.exit_code == 0
    assert result.output.strip() == 'URL:ftp://ftp.example.com/file.txt'


def test_url_or_path_disallowed_scheme():
    @click.command()
    @click.argument('source', type=UrlOrPath(allowed_protos=('http', 'https'), exists=False))
    def cmd(source):
        click.echo("OK")

    runner = CliRunner()
    result = runner.invoke(cmd, ['ftp://example.com/file.txt'])
    assert result.exit_code != 0
    assert 'ftp URLs are not allowed' in result.output


def test_url_or_path_scp_disabled():
    @click.command()
    @click.argument('source', type=UrlOrPath(scp_assumed_proto=None, exists=False))
    def cmd(source):
        click.echo("OK")

    runner = CliRunner()
    result = runner.invoke(cmd, ['git@github.com:user/repo.git'])
    assert result.exit_code != 0
    assert 'URL scheme is required' in result.output


def test_url_or_path_windows_path_not_confused_with_scp(cmd_url_or_path):
    # Paths like C:\Users\user@domain should be treated as paths, not URLs
    runner = CliRunner()
    result = runner.invoke(cmd_url_or_path, ['C:\\Users\\test'])
    assert result.exit_code == 0
    assert result.output.strip().startswith('PATH:')


def test_temp_dir_cleanup():
    """Test that PathAutoCleanup cleans up when needs_cleanup=True"""
    temp_path = Path(tempfile.mkdtemp())
    (temp_path / 'test.txt').write_text('hello')

    assert temp_path.exists()

    with PathAutoCleanup(temp_path, needs_cleanup=True) as td:
        assert td.exists()
        assert (td / 'test.txt').read_text() == 'hello'

    assert not temp_path.exists()


def test_temp_dir_no_cleanup():
    """Test that PathAutoCleanup doesn't clean up when needs_cleanup=False"""
    temp_path = Path(tempfile.mkdtemp())
    (temp_path / 'test.txt').write_text('hello')

    try:
        with PathAutoCleanup(temp_path, needs_cleanup=False) as td:
            assert td.exists()

        assert temp_path.exists()
    finally:
        # Clean up manually
        import shutil
        shutil.rmtree(temp_path)


def test_temp_dir_manual_cleanup():
    """Test manual cleanup of PathAutoCleanup"""
    temp_path = Path(tempfile.mkdtemp())
    td = PathAutoCleanup(temp_path, needs_cleanup=True)

    assert temp_path.exists()
    td.cleanup()
    assert not temp_path.exists()

    # Calling cleanup again should be safe
    td.cleanup()


def test_temp_dir_fspath():
    """Test that PathAutoCleanup works as os.PathLike"""
    import os
    temp_path = Path(tempfile.mkdtemp())

    try:
        td = PathAutoCleanup(temp_path, needs_cleanup=False)
        # Should work with os.path functions
        assert os.path.exists(td)
        assert os.path.isdir(td)
    finally:
        import shutil
        shutil.rmtree(temp_path)


def test_archive_dir_local_dir():
    """Test ArchiveDir with a local directory"""
    runner = CliRunner()
    with runner.isolated_filesystem():
        test_dir = Path('testdir')
        test_dir.mkdir()
        (test_dir / 'file.txt').write_text('content')

        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as path:
                assert path.is_dir()
                assert (path / 'file.txt').read_text() == 'content'
                click.echo('OK')

        result = runner.invoke(cmd, [str(test_dir)])
        assert result.exit_code == 0
        assert 'OK' in result.output
        # Local dir should still exist after
        assert test_dir.exists()


def test_archive_dir_local_zip():
    """Test ArchiveDir with a local zip file"""
    runner = CliRunner()
    with runner.isolated_filesystem():
        import zipfile

        # Create a test zip
        zip_path = Path('test.zip')
        with zipfile.ZipFile(zip_path, 'w') as zf:
            zf.writestr('file.txt', 'zipped content')

        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as path:
                assert path.is_dir()
                assert (path / 'file.txt').read_text() == 'zipped content'
                click.echo('OK')

        result = runner.invoke(cmd, [str(zip_path)])
        assert result.exit_code == 0
        assert 'OK' in result.output
        # Original zip should still exist
        assert zip_path.exists()


def test_archive_dir_tar():
    """Test ArchiveDir with a tar file"""
    runner = CliRunner()
    with runner.isolated_filesystem():
        import tarfile

        # Create a test tar
        tar_path = Path('test.tar')
        with tarfile.open(tar_path, 'w') as tf:
            # Create a file in memory and add it
            import io
            file_data = b'tar content'
            tarinfo = tarfile.TarInfo(name='file.txt')
            tarinfo.size = len(file_data)
            tf.addfile(tarinfo, io.BytesIO(file_data))

        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as path:
                assert path.is_dir()
                assert (path / 'file.txt').read_text() == 'tar content'
                click.echo('OK')

        result = runner.invoke(cmd, [str(tar_path)])
        assert result.exit_code == 0
        assert 'OK' in result.output
        assert tar_path.exists()


def test_archive_dir_tar_gz():
    """Test ArchiveDir with a tar.gz file"""
    runner = CliRunner()
    with runner.isolated_filesystem():
        import tarfile

        # Create a test tar.gz
        tar_path = Path('test.tar.gz')
        with tarfile.open(tar_path, 'w:gz') as tf:
            import io
            file_data = b'compressed tar content'
            tarinfo = tarfile.TarInfo(name='file.txt')
            tarinfo.size = len(file_data)
            tf.addfile(tarinfo, io.BytesIO(file_data))

        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as path:
                assert path.is_dir()
                assert (path / 'file.txt').read_text() == 'compressed tar content'
                click.echo('OK')

        result = runner.invoke(cmd, [str(tar_path)])
        assert result.exit_code == 0
        assert 'OK' in result.output
        assert tar_path.exists()


def test_archive_dir_tar_bz2():
    """Test ArchiveDir with a tar.bz2 file"""
    runner = CliRunner()
    with runner.isolated_filesystem():
        import tarfile

        # Create a test tar.bz2
        tar_path = Path('test.tar.bz2')
        with tarfile.open(tar_path, 'w:bz2') as tf:
            import io
            file_data = b'bzip2 tar content'
            tarinfo = tarfile.TarInfo(name='file.txt')
            tarinfo.size = len(file_data)
            tf.addfile(tarinfo, io.BytesIO(file_data))

        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as path:
                assert path.is_dir()
                assert (path / 'file.txt').read_text() == 'bzip2 tar content'
                click.echo('OK')

        result = runner.invoke(cmd, [str(tar_path)])
        assert result.exit_code == 0
        assert 'OK' in result.output
        assert tar_path.exists()
