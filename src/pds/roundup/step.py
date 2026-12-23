# encoding: utf-8

'''🤠 PDS Roundup: A step takes you further towards a complete roundup'''

from enum import Enum
from .errors import InvokedProcessError
from .util import (
    git_pull, commit, invoke, invokeGIT, findNextMicro, TAG_RE, VERSION_RE, get_branch_from_tag, delete_tags,
    has_active_workflow_run, get_rc_number,
)
import logging, github3, tempfile, zipfile, os, time

_logger = logging.getLogger(__name__)

# Placeholder for an upcoming release version that can't be determined
UNKNOWN_RELEASE = '«unknown»'

# How long to wait before trusting that a release tag has no workflow run in flight
RUN_VISIBILITY_DELAY_SECONDS = 10


class Step(object):
    '''An abstract step; executing steps comprises a roundup'''
    def __init__(self, assembly):
        '''Initialize a step with the given ``assembly``'''
        self.assembly = assembly

    def __repr__(self):
        return f'<{self.__class__.__name__}()>'

    def execute(self):
        raise NotImplementedError('Subclasses must implement ``execute``')

    def commit_version_bump(self):
        '''Hook: commit (locally, without pushing) any uncommitted version bump so it survives a
        ``git pull``. Return ``True`` if a commit was made that still needs pushing, else ``False``.
        By default there is nothing to commit; contexts whose version bump leaves the working
        tree dirty (e.g., Maven) override this.
        '''
        return False

    def push_version_bump(self):
        '''Hook: push the commit made by ``commit_version_bump``. Called only after the branch has
        been pulled, so the push is not rejected when the remote branch has advanced.
        '''
        pass

    def pull_branch(self):
        '''Pull the branch being rounded up, after committing the bumped version.

        Git refuses to merge when uncommitted changes (the bumped version) overlap with files changed
        upstream, so the bump must be committed first. It is pushed only after the pull, so that
        commits that landed on the remote branch in the meantime are merged rather than causing the
        push to be rejected.
        '''
        needs_push = self.commit_version_bump()
        git_pull(self.get_branch_ref())
        if needs_push:
            self.push_version_bump()

    def getRepository(self):
        '''Utility: get the name of the GitHub repository'''
        return self.assembly.context.environ.get('GITHUB_REPOSITORY').split('/')[1]

    def getToken(self):
        '''Utility: get the administrative GitHub token'''
        return self.assembly.context.environ.get('ADMIN_GITHUB_TOKEN')

    def getOwner(self):
        '''Utility: return the owning user/organization of the repository in use'''
        return self.assembly.context.environ.get('GITHUB_REPOSITORY').split('/')[0]

    def prune_finished_release_tags(self):
        '''Delete the ``release/*`` tags, except any whose own workflow run has not finished.

        A stable roundup learns its version from its ``release/*`` tag, so deleting that tag while the
        run is still going makes the run fail. An unstable roundup that started earlier, on a merge to
        ``main``, can still be pruning at that point.
        '''
        environ = self.assembly.context.environ
        api_url = environ.get('GITHUB_API_URL') or 'https://api.github.com'
        owner, repository, token = self.getOwner(), self.getRepository(), self.getToken()

        def in_use(tags):
            active_tags = {
                tag for tag in tags
                if has_active_workflow_run(api_url, owner, repository, tag, token)
            }
            candidates = [tag for tag in tags if tag not in active_tags]
            if candidates:
                # A tag can reach git before GitHub lists its run; wait once before confirming candidates.
                time.sleep(RUN_VISIBILITY_DELAY_SECONDS)
                active_tags.update(
                    tag for tag in candidates
                    if has_active_workflow_run(api_url, owner, repository, tag, token)
                )
            return active_tags

        delete_tags('release/*', skip_tags=in_use)

    def _determineFutureRelease(self, includeRC=False):
        '''Figure out the upcoming release version (``X.Y.Z``) from the ``release/X.Y[.Z]`` tag,
        or ``«unknown»`` if it can't be determined. With ``includeRC``, a release-candidate tag keeps
        its ``-rc.N`` suffix. For NASA-PDS/roundup-action#29.
        '''
        _logger.debug('🏷 Figuring out the future release')
        # Prefer the tag that triggered this run; a branch pull may have brought in a newer ``release/*`` tag
        tag = self.assembly.context.environ.get('GITHUB_REF_NAME', '')
        if not TAG_RE.match(tag):
            try:
                tag = invokeGIT(['describe', '--tags', '--abbrev=0', '--match', 'release/*']).strip()
                if not tag:
                    raise RuntimeError
            except (RuntimeError, InvokedProcessError):
                _logger.debug('🕊 Cannot determine what tag we are on for the future release, so using «unknown»')
                return UNKNOWN_RELEASE

        match = TAG_RE.match(tag)
        if not match:
            _logger.debug('🐎 This is not a ``release/`` tag, so using «unknown»')
            return UNKNOWN_RELEASE
        major, minor, micro = int(match.group(1)), int(match.group(2)), match.group(4)
        _logger.debug('🔖 Okay, we got version %d.%d.%s', major, minor, micro)
        if micro is None:
            _logger.debug('🔬 No micro release, so figuring out one by context')
            micro = findNextMicro()
        rc_n = get_rc_number(tag) if includeRC else None
        tag = f'{major}.{minor}.{micro}-rc.{rc_n}' if rc_n is not None else f'{major}.{minor}.{micro}'
        _logger.debug('🆕 Future release will be %s', tag)
        return tag

    def get_branch_ref(self):
        '''Utility: get the name of the branch reference for the repository being rounded up'''
        # Should this be main always for stable roundups? No this breaks requirements step for python builds.
        # ref_name = 'main' if self.assembly.isStable() else self.assembly.context.environ.get('GITHUB_REF_NAME', 'main')
        ref_name = self.assembly.context.environ.get('GITHUB_REF_NAME', 'main')
        # If GITHUB_REF_NAME is a tag (e.g., "release/3.23.0" or "v1.2.3"), determine the default branch
        # since git_pull() needs a branch reference, not a tag
        if TAG_RE.match(ref_name) or VERSION_RE.match(ref_name):
            branch = get_branch_from_tag(ref_name)
            _logger.debug('🔖 GITHUB_REF_NAME "%s" appears to be a tag; resolved to branch "%s"', ref_name, branch)
            return branch
        return ref_name


class StepName(Enum):
    '''Enumerated identifiers for each of the possible steps of a roundup'''
    artifactPublication = 'artifactPublication'
    build               = 'build'
    changeLog           = 'changeLog'
    cleanup             = 'cleanup'
    docPublication      = 'docPublication'
    docs                = 'docs'
    githubRelease       = 'githubRelease'
    integrationTest     = 'integrationTest'
    null                = 'null'
    preparation         = 'preparation'
    requirements        = 'requirements'
    unitTest            = 'unitTest'
    versionBump         = 'versionBump'
    versionCommit       = 'versionCommit'


# Common Steps
# ============
#
# The folowing are concrete Step classes that are shared between contexts;
# i.e., they're independent of Python, Maven, etc.


class NullStep(Step):
    '''This is a "null" or "no-op" step that does nothing.'''
    def execute(self):
        pass
        # But for development, this sure is handy:
        # import pdb;pdb.set_trace()
        # import subprocess
        # subprocess.run('/bin/sh')


class ChangeLogStep(Step):
    '''This step generates a PDS-style changelog'''

    # NASA-PDS/roundup-action#29: do not use these _sections anymore
    # _sections = '{"requirements":{"prefix":"**Requirements:**","labels":["requirement"]},' \
    #             ' "improvements":{"prefix":"**Improvements:**","labels":["enhancement"]},' \
    #             ' "defects":{"prefix":"**Defects:**","labels":["bug"]}}'
    #
    # Instead, use these (although I can't detect any differences between them):
    _sections = '{"requirements":{"prefix":"**Requirements:**","labels":["requirement"]},' \
                ' "improvements":{"prefix":"**Improvements:**","labels":["enhancement"]},' \
                ' "defects":{"prefix":"**Defects:**","labels":["bug"]}}'

    def execute(self):
        token = self.getToken()
        if not token:
            _logger.info('🤷‍♀️ No GitHub administrative token; cannot generate changelog')
            return
        self.pull_branch()
        invoke([
            'github_changelog_generator',
            '--user',
            self.getOwner(),
            '--project',
            self.getRepository(),
            '--output',
            'CHANGELOG.md',
            '--token',
            token,
            # NASA-PDS/roundup-action#29, include the next release in the changelog:
            '--future-release',
            self._determineFutureRelease(),
            '--configure-sections',
            self._sections,
            '--no-pull-requests',
            '--exclude-labels',
            'wontfix,duplicate,invalid,theme',
            '--issues-label',
            '**Other closed issues:**',
            '--issue-line-labels',
            # NASA-PDS/roundup-action#29, change these labels from this:
            # 's.low,s.medium,s.high,s.critical'
            # to this:
            's.critical,s.high,s.low,s.medium'
        ])
        commit('CHANGELOG.md', 'Update changelog', self.get_branch_ref())


class RequirementsStep(Step):
    '''This step generates a PDS-style requirements file'''
    def execute(self):
        token = self.getToken()
        if not token:
            _logger.info('🤷‍♀️ No GitHub administrative token; cannot generate requirements')
            return
        self.pull_branch()
        argv = [
            'requirement-report',
            '--format',
            'md',
            '--organization',
            self.getOwner(),
            '--repository',
            self.getRepository(),
            '--output',
            'docs/requirements/',
            '--token',
            token
        ]
        if not self.assembly.isStable():
            argv.append('--dev')
        else:
            # NASA-PDS/roundup-action#194: the release tag doesn't exist yet, so name the upcoming release
            release = self._determineFutureRelease(includeRC=True)
            if release != UNKNOWN_RELEASE:
                argv.extend(['--release', f'v{release}'])
        generatedFile = invoke(argv).strip()
        if not generatedFile:
            _logger.warn('🤨 Did not get a requirements file from the requirement-report; will skip it')
            return
        commit(generatedFile, 'Update requirements', self.get_branch_ref())


class DocPublicationStep(Step):
    def getDocDir(self):
        if self.assembly.context.args.documentation_dir:
            return self.assembly.context.args.documentation_dir
        else:
            return self.default_documentation_dir

    def execute(self):
        token = self.getToken()
        if not token:
            _logger.info('🤷‍♀️ No GitHub administrative token; cannot send doc artifacts to GitHub')
            return
        github = github3.login(token=token)
        repo = github.repository(self.getOwner(), self.getRepository())

        # 😮 TODO: There's a race here. This code is looking for the *latest* release, which
        # we assume was made by the earlier ``StepName.githubRelease`` step. It's possible someone
        # could create another release in between these steps! It'd be better if we fetched the
        # release being worked on directly.
        tmpFileName, docDir = None, self.getDocDir()
        try:
            release = repo.releases().next()  # ← here
        except StopIteration:
            _logger.info('🧐 No releases found at all, so I cannot publish documentation assets to them')
            return

        try:
            # Make a ZIP archive of the docs
            fd, tmpFileName = tempfile.mkstemp('.zip')
            foundFiles = False
            with zipfile.ZipFile(os.fdopen(fd, 'wb'), 'w') as zf:
                for folder, subdirs, filenames in os.walk(docDir):
                    for fn in filenames:
                        path = os.path.join(folder, fn)
                        # Avoid things like Unix-domain sockets if they just happen to appear:
                        if os.path.isfile(path):
                            foundFiles = True
                            zf.write(path, path[len(docDir) + 1:])

            if not foundFiles:
                _logger.info('🧐 No doc files in %s, so I am not updating the `documentation.zip` asset', docDir)
                parent = os.path.abspath(os.path.join(docDir, '..'))
                if os.path.isdir(parent):
                    _logger.debug('🙁 Here is what is in the doc dir parent %s:', parent)
                    invoke(['/bin/ls', '-lR', parent])
                else:
                    _logger.debug('🙁 Doc dir parent %s does not exist either', parent)
                return

            # Remove any existing ``documentation.zip``
            for asset in release.assets():
                if asset.name == 'documentation.zip':
                    asset.delete()
                    break

            # Add the new ZIP file as a downloadable asset
            with open(tmpFileName, 'rb') as tmpFile:
                release.upload_asset('application/zip', 'documentation.zip', tmpFile, 'Documentation (zip)')

            # Per NASA-PDS/roundup-action#28 we also publish the documentation to GitHub pages—but for
            # stable releases only.
            if self.assembly.isStable():
                # https://github.com/NASA-PDS/roundup-action/issues/49
                # Warn if there isn't a doc dir but don't fail catastrophically
                if not os.path.isdir(docDir):
                    _logger.warning("🧐 The doc dir «%s» doesn't exist, so skipping doc publication", docDir)
                    return
                # See https://github.com/X1011/git-directory-deploy for details on ``deploy.sh``
                # which is now part of the ``github-actions-base``.
                invoke([
                    'env',
                    'GIT_DEPLOY_DIR=' + docDir,
                    'GIT_DEPLOY_BRANCH=gh-pages',
                    'GIT_DEPLOY_REPO=origin',
                    '/usr/local/bin/deploy.sh',
                    '--allow-empty',
                ])
        finally:
            if tmpFileName is not None: os.remove(tmpFileName)
