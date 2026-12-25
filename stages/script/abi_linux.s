# SPDX-License-Identifier: Apache-2.0
# SysV requires the vector argument count in AL for variadic libc calls.
.text
.globl crust_sj_open
.type crust_sj_open,@function
crust_sj_open:
 endbr64
 xor %eax,%eax
 jmp open@PLT
.size crust_sj_open,.-crust_sj_open

.globl crust_sj_ioctl
.type crust_sj_ioctl,@function
crust_sj_ioctl:
 endbr64
 xor %eax,%eax
 jmp ioctl@PLT
.size crust_sj_ioctl,.-crust_sj_ioctl
.section .note.GNU-stack,"",@progbits
