import contextlib
import os
import shutil
import tempfile
from pathlib import Path

import law
import luigi

from pocket_coffea.law_tasks import refusals, sources

law.contrib.load("wlcg")
# a task's refusal before anything runs is logged as its message, not a traceback
refusals.install()


class BaseTask(law.Task):
    version = luigi.Parameter(description="Version of the task", default="")

    @property
    def base_store(self) -> Path:
        """The base path where all output files of tasks are stored.

        :return: Environment variable ANALYSIS_STORE
        :rtype: Path
        """
        return Path(os.environ["ANALYSIS_STORE"])

    @property
    def version_store(self) -> Path:
        """The base path where all output files of tasks are stored
        for a specific version.

        :return: base_store for specific version
        :rtype: Path
        """
        return Path(self.base_store, self.version)

    def local_path(self, *path: str) -> Path:
        """Return path to a location in the local store.
        Is always prepended with environment variable $ANALYSIS_STORE.
        Pass multiple path parts as separate arguments.

        :return: joined ANALYSIS_STORE with `store_parts` and arguments
        :rtype: str
        """
        parts = [str(p) for p in self.store_parts() + path]
        # NOTE: should we use law config `local_fs` instead of os.environ?
        return Path(os.environ["ANALYSIS_STORE"], *parts)

    def local_file_target(self, *path: str) -> law.LocalFileTarget:
        """Return a LocalFileTarget for the given path(s).
        Pass multiple path parts as separate arguments.

        :return: LocalFileTarget for the given path
        :rtype: law.LocalFileTarget
        """
        return law.LocalFileTarget(self.local_path(*path))

    def local_directory_target(self, *path: str) -> law.LocalDirectoryTarget:
        """Return a LocalDirectoryTarget for the given path(s).
        Pass multiple path parts as separate arguments.

        :return: LocalDirectoryTarget for the given path
        :rtype: law.LocalDirectoryTarget
        """
        return law.LocalDirectoryTarget(self.local_path(*path))

    def wlcg_path(self, *path: str) -> Path:
        """Return path to a location in the WLCG store.
        Pass multiple path parts as separate arguments.

        :return: joined store_parts and arguments
        :rtype: str
        """
        parts = [str(p) for p in self.store_parts() + path]
        return Path(*parts)

    def wlcg_file_target(self, *path: str, **kwargs) -> str:
        """Return a WLCGFileTarget for the given path(s).
        Pass multiple path parts as separate arguments.
        Will be prepended with the store's base path set in law.cfg.

        :return: WLCGFileTarget for the given path
        :rtype: str
        """
        return law.wlcg.WLCGFileTarget(self.wlcg_path(*path), **kwargs)

    def wlcg_directory_target(self, *path: str, **kwargs) -> str:
        """Return a WLCGDirectoryTarget for the given path(s).
        Pass multiple path parts as separate arguments.
        Will be prepended with the store's base path set in law.cfg.

        :return: WLCGDirectoryTarget for the given path
        :rtype: str
        """
        return law.wlcg.WLCGDirectoryTarget(self.wlcg_path(*path), **kwargs)

    @contextlib.contextmanager
    def scratch_output(self, directory=None):
        """Write a task's outputs in a new scratch directory beside ``directory`` (default:
        the task's local_path), and move them into it only when the block succeeds. A task
        that fails half-way then leaves no output that looks complete, and runs again.

        :yield: the scratch directory, as a Path
        """
        directory = Path(directory or self.local_path())
        directory.parent.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix=f".{directory.name}.", suffix=".tmp", dir=directory.parent))
        try:
            yield scratch
            directory.mkdir(exist_ok=True)
            for item in scratch.iterdir():
                target = directory / item.name
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                os.replace(item, target)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def sources_part(self) -> str:
        """The part of the store path that changes with the configuration (--cfg): the
        config file, the modules it imports from its directory, its parameter files and
        the PocketCoffea version (law_tasks.sources). A change makes a new directory."""
        return f"src-{sources.sources_hash(self.cfg)}"

    def store_parts(self) -> tuple[str]:
        """Tuple of parts that get added to the store path (local/wlcg).
        Can be overridden in subclasses to add more parts.

        :return: Task class name and version
        :rtype: tuple[str]
        """
        parts = (self.__class__.__name__,)
        if self.version is not None:
            parts = (self.version, *parts)

        return parts


class BaseTaskWithTest(BaseTask):
    test = luigi.BoolParameter(
        description="Run in test mode. Implementation depends on task", default=False
    )

    def store_parts(self) -> tuple[str]:
        if self.test:
            return super().store_parts() + ("test",)
        return super().store_parts()
