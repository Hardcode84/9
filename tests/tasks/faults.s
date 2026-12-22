# SPDX-License-Identifier: Apache-2.0
# Only the host calls these functions during the failure tests.
.data
.balign 8
remaining: .quad 0
thread_count: .quad 0
.text
.globl fail_allocation
fail_allocation:
    movq %rdi, remaining(%rip)
    ret
.globl __wrap_calloc
__wrap_calloc:
    cmpq $0, remaining(%rip)
    je __real_calloc
    subq $1, remaining(%rip)
    jne __real_calloc
    xorl %eax, %eax
    ret
.globl __wrap_pthread_create
__wrap_pthread_create:
    addq $1, thread_count(%rip)
    cmpq $2, thread_count(%rip)
    jne __real_pthread_create
    movl $11, %eax
    ret
.section .note.GNU-stack,"",@progbits
