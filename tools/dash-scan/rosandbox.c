#define _GNU_SOURCE
#include <stddef.h>
#include <fcntl.h>
#include <errno.h>
#include <unistd.h>
#include <stdio.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <linux/audit.h>
#define ARG(n) offsetof(struct seccomp_data, args[n])
#define NR offsetof(struct seccomp_data, nr)
#define DENY BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|(EROFS&SECCOMP_RET_DATA))
#define WFLAGS (O_WRONLY|O_RDWR|O_CREAT|O_TRUNC|O_APPEND)
#define BLK(nr) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, nr, 0, 1), DENY
int main(int argc, char **argv){
  struct sock_filter f[] = {
    BPF_STMT(BPF_LD|BPF_W|BPF_ABS, NR),
    BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_openat, 0, 4),
    BPF_STMT(BPF_LD|BPF_W|BPF_ABS, ARG(2)),
    BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K, WFLAGS, 0, 1),
    DENY,
    BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW),
    BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_open, 0, 4),
    BPF_STMT(BPF_LD|BPF_W|BPF_ABS, ARG(1)),
    BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K, WFLAGS, 0, 1),
    DENY,
    BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW),
    BLK(__NR_openat2), BLK(__NR_creat), BLK(__NR_mkdir), BLK(__NR_mkdirat), BLK(__NR_rmdir),
    BLK(__NR_unlink), BLK(__NR_unlinkat), BLK(__NR_rename), BLK(__NR_renameat), BLK(__NR_renameat2),
    BLK(__NR_link), BLK(__NR_linkat), BLK(__NR_symlink), BLK(__NR_symlinkat),
    BLK(__NR_chmod), BLK(__NR_fchmod), BLK(__NR_fchmodat), BLK(__NR_chown), BLK(__NR_fchown),
    BLK(__NR_fchownat), BLK(__NR_lchown), BLK(__NR_truncate), BLK(__NR_ftruncate),
    BLK(__NR_utime), BLK(__NR_utimes), BLK(__NR_utimensat), BLK(__NR_futimesat),
    BLK(__NR_setxattr), BLK(__NR_lsetxattr), BLK(__NR_fsetxattr), BLK(__NR_fallocate),
    BLK(__NR_mknod), BLK(__NR_mknodat), BLK(__NR_connect),
    BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW),
  };
  struct sock_fprog p = {sizeof(f)/sizeof(f[0]), f};
  if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0) || prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &p)) { perror("seccomp"); return 1; }
  execvp(argv[1], argv+1); perror("exec"); return 1;
}
