# SPDX-License-Identifier: Apache-2.0
# Assemble each operation with an independent length prefix.
.intel_syntax noprefix
.text

.macro op insn:vararg
    .byte 9f - . - 1
    \insn
9:
.endm

op endbr64
op movabs rax, 0x1122334455667788
op mov rax, [rdi + 0x12348]
op mov r10, [rdi + 0x12348]
op mov [rdi + 0x12348], rax
op add rax, [rdi + 0x12348]
op mov r9d, 0x12345678

.macro access write, width, insn:vararg
    .byte 9f - . - 1
    and rax, rcx
    .if \write
        cmp rax, r8
    .else
        cmp rax, 8
    .endif
    jb 1f
    {disp8} lea r11, [rax + \width - 1]
    cmp r11, rcx
    jbe 2f
1:
    mov eax, r9d
    ret
2:
    \insn
9:
.endm

access 0, 1, movzx eax, byte ptr [rsi + rax]
access 0, 2, movzx eax, word ptr [rsi + rax]
access 0, 4, mov eax, [rsi + rax]
access 0, 8, mov rax, [rsi + rax]
access 1, 1, mov [rsi + rax], r10b
access 1, 2, mov [rsi + rax], r10w
access 1, 4, mov [rsi + rax], r10d
access 1, 8, mov [rsi + rax], r10

op add rax, rdx
op imul r10, rax
op movzx eax, al
op movzx eax, ax
op mov eax, eax
op test rax, rax
op movsx rax, al
op movsx rax, ax
op movsxd rax, eax
op btc rax, 63
op btc eax, 31
op neg rax
op xor eax, 1
op not rax
op setl al
op setg al
op setle al
op setge al
op sete al
op setne al
op setb al
op seta al
op setbe al
op setae al
op add rax, r10
op sub rax, r10
op imul rax, r10
op and rax, r10
op or rax, r10
op xor rax, r10
op cmp al, r10b
op cmp ax, r10w
op cmp eax, r10d
op cmp rax, r10
op ucomisd xmm1, xmm0
op ucomisd xmm0, xmm1
op ucomiss xmm1, xmm0
op ucomiss xmm0, xmm1
op setnp r11b
op and al, r11b
op setp r11b
op or al, r11b
op movq xmm0, rax
op movq xmm1, r10
op addsd xmm0, xmm1
op subsd xmm0, xmm1
op mulsd xmm0, xmm1
op divsd xmm0, xmm1
op addss xmm0, xmm1
op subss xmm0, xmm1
op mulss xmm0, xmm1
op divss xmm0, xmm1
op movq rax, xmm0

.byte 9f - . - 1
xor eax, eax
ret
9:
