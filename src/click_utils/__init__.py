import click
import urllib.parse, urllib.request
from pathlib import Path
from typing import Union, Optional
import os
import re
import tempfile
import shutil

_all__ = ('OptionEatAll', 'UrlOrPath', 'ArchiveDir', 'PathAutoCleanup')

class OptionEatAll(click.Option):
    """
    Option class for click that allows nargs=-1 for options

    Derived from https://stackoverflow.com/a/48394004/1941632
    """
    def __init__(self, *args, **kwargs):
        nargs = kwargs.pop('nargs', -1)
        if nargs != -1:
            raise ValueError('nargs, if set, must be -1 not {}'.format(nargs))
        if 'default' not in kwargs:
            kwargs['default'] = ()
        if 'type' not in kwargs:
            kwargs['type'] = tuple
        super(OptionEatAll, self).__init__(*args, **kwargs)
        self._previous_parser_process = None
        self._eat_all_parser = None

    def add_to_parser(self, parser, ctx):

        def parser_process(value, state):
            # method to hook to the parser.process
            done = False
            value = [value]
            # grab everything up to the next option
            while state.rargs and not done:
                for prefix in self._eat_all_parser.prefixes:
                    if state.rargs[0].startswith(prefix):
                        done = True
                if not done:
                    value.append(state.rargs.pop(0))
            value = tuple(value)

            # call the actual process
            self._previous_parser_process(value, state)

        retval = super(OptionEatAll, self).add_to_parser(parser, ctx)
        for name in self.opts:
            our_parser = parser._long_opt.get(name) or parser._short_opt.get(name)
            if our_parser:
                self._eat_all_parser = our_parser
                self._previous_parser_process = our_parser.process
                our_parser.process = parser_process
                break
        return retval


class UrlOrPath(click.Path):
    """
    Extended version of click.Path that also accepts URLs
    """
    name = 'URL or Path'

    def __init__(self,
                 *args,
                 allowed_protos = ('http', 'https', 'file', 'ftp', 'ftps', 'sftp', 'git+ssh'),
                 scp_assumed_proto='git+ssh',
                 **kwargs
        ):
        """
        :param allowed_protos: A list of allowed protocols to parse for URLs.
        :param scp_assumed_proto: The protocol to assume for SCP-like syntax (e.g. "git@host:path"). 
            Use None to disable recognizing SCP-like syntax.
        """
        super().__init__(*args, **kwargs)
        self.allowed_protos=allowed_protos
        self.scp_assumed_proto=scp_assumed_proto

    def convert(
        self,
        value: Union[str, os.PathLike[str], urllib.parse.ParseResult],
        param: Optional[click.Parameter],
        ctx: Optional[click.Context],
    ) -> Union[str, bytes, os.PathLike[str], urllib.parse.ParseResult]:
        if value is None:
            return None
        if isinstance(value, (urllib.parse.ParseResult, os.PathLike)):
            return value

        # Check for SCP-like syntax (git@host:path) before treating as file path
        # Pattern: user@host:path (but not scheme://...)
        scp_pattern = r'^([^@:/]+@[^:/]+):(.+)$'
        if match := re.match(scp_pattern, value):
            if self.scp_assumed_proto is None:
                self.fail(f"URL scheme is required", param, ctx)
            user_host, path = match.groups()
            url = f'{self.scp_assumed_proto}://{user_host}/{path}'
            return urllib.parse.urlparse(url)

        parsed = urllib.parse.urlparse(value)
        # Only treat as URL if scheme is multi-character (to avoid Windows drive letters like C:)
        if parsed.scheme and len(parsed.scheme) > 1:
            if parsed.scheme == 'file':
                # Convert file URLs to actual paths
                return super().convert(urllib.request.url2pathname(value), param, ctx)
            elif parsed.scheme in self.allowed_protos:
                return parsed
            else:
                # It's a URL but not an allowed scheme
                self.fail(f"{parsed.scheme} URLs are not allowed.", param, ctx)

        return super().convert(value, param, ctx)


class PathAutoCleanup:
    """
    Context manager that wraps a Path and ensures cleanup on exit.
    Tracks whether the path was created by us (needs_cleanup=True) or was user-provided.
    """
    def __init__(self, path: Path, needs_cleanup: bool = False):
        self.path = path
        self.needs_cleanup = needs_cleanup
        self._cleaned = False

    def __enter__(self):
        return self.path

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.needs_cleanup and not self._cleaned:
            self.cleanup()
        return False

    def cleanup(self):
        """Manually clean up the temporary directory/file."""
        if self._cleaned:
            return

        if self.path.exists():
            if self.path.is_dir():
                shutil.rmtree(self.path)
            else:
                self.path.unlink()
        self._cleaned = True

    def __fspath__(self):
        """Allow PathAutoCleanup to be used anywhere a Path is expected."""
        return str(self.path)

    def __repr__(self):
        return f"PathAutoCleanup({self.path!r}, needs_cleanup={self.needs_cleanup})"


class ArchiveDir(UrlOrPath):
    """
    Accepts various directory sources and returns a PathAutoCleanup context manager.

    Supported inputs:
    - Local directory path
    - Local archive file (zip, tar, tar.gz, tar.bz2, tar.xz, etc.)
    - URL to an archive file
    - Git repository URL (git+ssh://, git+https://, or SCP syntax like git@host:path)

    Returns a PathAutoCleanup (context manager wrapping a Path) to a directory.

    Usage:
        @click.command()
        @click.argument('source', type=ArchiveDir())
        def cmd(source):
            with source as dir_path:
                # Use dir_path as a normal Path
                for file in dir_path.iterdir():
                    print(file)
            # Temp directories automatically cleaned up on exit

    Cleanup behavior:
    - User-provided local directories: NOT cleaned up
    - User-provided archive files: original file preserved, extracted temp dir cleaned up
    - Downloaded/cloned resources: ALL temp files/dirs cleaned up
    """
    def __init__(self):
        super().__init__(
            exists=True,
            file_okay=True,  # Allows zip files
            dir_okay=True,
            readable=True,
            allowed_protos=('http', 'https', 'file', 'ftp', 'ftps', 'sftp', 'git+ssh', 'git+http', 'git+https'),
            scp_assumed_proto='git+ssh',
        )

    def convert(
        self,
        value: Union[str, os.PathLike[str], urllib.parse.ParseResult],
        param: Optional[click.Parameter],
        ctx: Optional[click.Context],
    ) -> PathAutoCleanup:
        path_or_url = super().convert(value, param, ctx)
        needs_cleanup = False

        if isinstance(path_or_url, urllib.parse.ParseResult):
            needs_cleanup = True
            if path_or_url.scheme.startswith('git+') or path_or_url.path.endswith('.git'):
                # Clone the git repo to a temp folder
                temp_dir = tempfile.mkdtemp()
                if path_or_url.scheme in ('ssh', 'git+ssh'):
                    # Reconstruct SSH URL
                    username = path_or_url.username or 'git'
                    git_ref = f"{username}@{path_or_url.hostname}:{path_or_url.path.lstrip('/')}"
                else:
                    git_ref = urllib.parse.urlunparse(path_or_url)
                    if git_ref.startswith('git+'):
                        git_ref = git_ref[4:]

                from subprocess import run, CalledProcessError
                try:
                    result = run(
                        ['git', 'clone', git_ref, temp_dir, '--single-branch', '--depth', '1'],
                        capture_output=True,
                        check=True,
                        text=True
                    )
                except CalledProcessError as e:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    self.fail(f"Git clone failed: {e.stderr}", param, ctx)
                except FileNotFoundError:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    self.fail("git command not found", param, ctx)

                path_or_url = temp_dir
            else:
                # Fetch the contents of the URL to a temp file
                try:
                    with urllib.request.urlopen(urllib.parse.urlunparse(path_or_url)) as response:
                        with tempfile.NamedTemporaryFile(delete=False) as temp_file:
                            temp_file.write(response.read())
                            path_or_url = temp_file.name
                except Exception as e:
                    self.fail(f"Failed to download URL: {e}", param, ctx)

        # At this point we should be able to assume path_or_url is a path, convert to Path object
        if not isinstance(path_or_url, Path):
            path_or_url = Path(path_or_url)

        if path_or_url.is_dir():
            return PathAutoCleanup(path_or_url, needs_cleanup=needs_cleanup)

        # Check if it's an archive file and extract it
        from mimetypes import guess_type
        import zipfile
        import tarfile

        mimetype, _ = guess_type(path_or_url)

        # Try to extract as zip
        if mimetype == 'application/zip':
            try:
                with zipfile.ZipFile(path_or_url) as zip_file:
                    temp_dir = tempfile.mkdtemp()
                    zip_file.extractall(temp_dir)
                    # Clean up the downloaded zip file if we created it
                    if needs_cleanup:
                        path_or_url.unlink()
                    return PathAutoCleanup(Path(temp_dir), needs_cleanup=True)
            except zipfile.BadZipFile:
                if needs_cleanup:
                    path_or_url.unlink()
                self.fail(f"Invalid zip file: {path_or_url}", param, ctx)

        # Try to extract as tar (handles .tar, .tar.gz, .tar.bz2, .tar.xz, etc.)
        # Check both mimetype and file extension
        tar_mimetypes = ('application/x-tar', 'application/x-gtar', 'application/gzip',
                         'application/x-bzip2', 'application/x-xz')
        tar_extensions = ('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')

        if mimetype in tar_mimetypes or any(str(path_or_url).endswith(ext) for ext in tar_extensions):
            try:
                # tarfile.open() automatically detects compression
                with tarfile.open(path_or_url) as tar_file:
                    temp_dir = tempfile.mkdtemp()
                    # Use data filter for security (Python 3.12+) or default safe behavior
                    try:
                        tar_file.extractall(temp_dir, filter='data')
                    except TypeError:
                        # Python < 3.12 doesn't have filter parameter
                        tar_file.extractall(temp_dir)
                    # Clean up the downloaded tar file if we created it
                    if needs_cleanup:
                        path_or_url.unlink()
                    return PathAutoCleanup(Path(temp_dir), needs_cleanup=True)
            except (tarfile.TarError, OSError) as e:
                if needs_cleanup:
                    path_or_url.unlink()
                self.fail(f"Invalid tar file: {path_or_url} - {e}", param, ctx)

        self.fail(f"Unsupported file type: {mimetype}", param, ctx)
        