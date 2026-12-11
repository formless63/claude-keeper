/* A stand-in for the native `claude` binary in test_update_e2e.py. Built into
 * ~/.local/share/claude/versions/<v> so /proc/<pid>/exe names a version.
 *   <stub> agents --json      prints []
 *   <stub> daemon status      exits 1 (no daemon)
 *   <stub> update             prints "up to date"
 *   <stub> [--resume ID] ...  an "interactive session": writes
 *       ~/.claude/sessions/<pid>.json (session id from --resume or $STUB_SID,
 *       status from $STUB_STATUS, pane from $TMUX_PANE), appends its argv to
 *       ~/stub.log, draws a prompt line and waits; SIGTERM removes the file. */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static char path[4096];

static void bye(int sig) { (void)sig; unlink(path); _exit(0); }

int main(int argc, char **argv) {
    const char *home = getenv("HOME");
    if (argc > 1 && !strcmp(argv[1], "agents")) { puts("[]"); return 0; }
    if (argc > 1 && !strcmp(argv[1], "daemon")) { return 1; }
    if (argc > 1 && !strcmp(argv[1], "update")) { puts("Claude Code is up to date"); return 0; }
    const char *sid = getenv("STUB_SID"), *status = getenv("STUB_STATUS"), *pane = getenv("TMUX_PANE");
    const char *name = NULL;
    for (int i = 1; i + 1 < argc; i++) {
        if (!strcmp(argv[i], "--resume")) sid = argv[i + 1];
        if (!strcmp(argv[i], "-n") || !strcmp(argv[i], "--name")) name = argv[i + 1];
    }
    if (!sid || !home) return 2;
    char cwd[2048], logp[4096], self[4096];
    if (!getcwd(cwd, sizeof cwd)) return 2;
    ssize_t n = readlink("/proc/self/exe", self, sizeof self - 1);
    self[n > 0 ? n : 0] = 0;
    snprintf(logp, sizeof logp, "%s/stub.log", home);
    FILE *lf = fopen(logp, "a");
    if (lf) {
        fprintf(lf, "%s", self);
        for (int i = 1; i < argc; i++) fprintf(lf, " %s", argv[i]);
        fputc('\n', lf);
        fclose(lf);
    }
    snprintf(path, sizeof path, "%s/.claude/sessions/%d.json", home, (int)getpid());
    FILE *f = fopen(path, "w");
    if (!f) return 2;
    fprintf(f, "{\"pid\": %d, \"sessionId\": \"%s\", \"cwd\": \"%s\", \"kind\": \"interactive\", "
               "\"tmux\": \"t:@0.%s\", \"status\": \"%s\", \"updatedAt\": 1, \"version\": \"stub\"",
            (int)getpid(), sid, cwd, pane ? pane : "", status ? status : "idle");
    if (name) fprintf(f, ", \"name\": \"%s\", \"nameSource\": \"user\"", name);
    fputs("}\n", f);
    fclose(f);
    signal(SIGTERM, bye);
    printf("\n\xe2\x94\x80\xe2\x94\x80\xe2\x94\x80\n\xe2\x9d\xaf \n\xe2\x94\x80\xe2\x94\x80\xe2\x94\x80\n");
    fflush(stdout);
    for (;;) pause();
}
