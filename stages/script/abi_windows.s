# SPDX-License-Identifier: Apache-2.0
# Windows x64 entry to the private register convention in proofs/script/native.s.
.text
.globl crust_sj_enter
.seh_proc crust_sj_enter
crust_sj_enter:
 endbr64
 push %rdi
 .seh_pushreg %rdi
 push %rsi
 .seh_pushreg %rsi
 push %r12
 .seh_pushreg %r12
 sub $16,%rsp
 .seh_stackalloc 16
 .seh_endprologue
 mov %rcx,%rax
 mov %rdx,%rdi
 mov %r8,%rsi
 mov %r9,%rdx
 mov 80(%rsp),%rcx
 mov 88(%rsp),%r8
 mov 96(%rsp),%r9
 mov %r9,(%rsp)
 # R12 anchors the guest return address across temporary pushes and callbacks.
 lea -8(%rsp),%r12
 call *%rax
 add $16,%rsp
 pop %r12
 pop %rsi
 pop %rdi
 ret
.seh_endproc

# Each call from the script has an aligned caller stack and no home space.
.macro bridge name,target,service
.globl \name
.seh_proc \name
\name:
 endbr64
 sub $40,%rsp
 .seh_stackalloc 40
 .seh_endprologue
 mov %rdi,%rcx
 .if \service
 mov %edx,%r8d
 mov %rsi,%rdx
 .endif
 call \target
 add $40,%rsp
 ret
.seh_endproc
.endm

bridge crust_sj_poll,crust_sj_check,0
bridge crust_sj_import,crust_sj_service,1

# Aligned x86-64 loads and stores provide the flag ordering. XCHG with
# memory is locked. The reference count uses 64-bit locked operations.
.globl crust_sj_pending
crust_sj_pending:
 mov (%rcx),%eax
 ret

.globl crust_sj_store_release
crust_sj_store_release:
 mov %edx,(%rcx)
 ret

.globl crust_sj_swap_acquire
crust_sj_swap_acquire:
 mov %edx,%eax
 xchg %eax,(%rcx)
 ret

.globl crust_sj_retain
crust_sj_retain:
 lock incq (%rcx)
 ret

.globl crust_sj_drop
crust_sj_drop:
 mov $-1,%rax
 lock xadd %rax,(%rcx)
 ret
