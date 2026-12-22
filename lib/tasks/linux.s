# SPDX-License-Identifier: Apache-2.0
.text
# Linux x86-64 futex(word, op, value, NULL, NULL, 0)
.globl ts_futex
ts_futex:
    xorl %r10d, %r10d
    xorl %r8d, %r8d
    xorl %r9d, %r9d
    movl $202, %eax
    syscall
    ret
.section .note.GNU-stack,"",@progbits
