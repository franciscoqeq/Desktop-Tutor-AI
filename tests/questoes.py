"""Questões originais de computação, com gabarito.

Servem para medir a leitura agora e, com o Claude conectado, para conferir as explicações.
Linhas iniciadas por "|" são código e aparecem em fonte monoespaçada.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Questao:
    id: str
    disciplina: str
    enunciado: str
    gabarito: str


QUESTOES = [
    Questao(
        "complexidade",
        "Algoritmos",
        """Questão 1. Considere o trecho abaixo. Qual é a complexidade
de tempo no pior caso, em função de n?
|for (int i = 0; i < n; i++) {
|    for (int j = i; j < n; j++) {
|        soma += v[i] * v[j];
|    }
|}
a) O(n)   b) O(n log n)   c) O(n²)   d) O(2ⁿ)""",
        "c) O(n²)",
    ),
    Questao(
        "recursao",
        "Python",
        """Questão 2. O que a função retorna para f(5)?
|def f(n):
|    if n < 2:
|        return n
|    return f(n - 1) + f(n - 2)""",
        "5",
    ),
    Questao(
        "ponteiros",
        "C",
        """Questão 3. Qual é a saída do programa em C?
|int v[] = {10, 20, 30};
|int *p = v;
|*(p + 1) += 5;
|printf("%d %d\\n", *p, v[1]);""",
        "10 25",
    ),
    Questao(
        "strings",
        "Java",
        """Questão 4. O que é impresso pelo código Java abaixo?
|String a = "TI";
|String b = new String("TI");
|System.out.println(a == b);
|System.out.println(a.equals(b));""",
        "false e depois true",
    ),
    Questao(
        "juncao",
        "SQL",
        """Questão 5. Liste os alunos que não têm nenhuma matrícula.
Complete a consulta:
|SELECT a.nome
|FROM aluno a
|LEFT JOIN matricula m ON m.aluno_id = a.id
|WHERE ________;""",
        "m.aluno_id IS NULL",
    ),
    Questao(
        "subrede",
        "Redes de computadores",
        """Questão 6. Um host tem o endereço 192.168.10.77/26.
Determine o endereço de rede, o de broadcast e a
quantidade de hosts válidos na sub-rede.""",
        "rede 192.168.10.64, broadcast 192.168.10.127, 62 hosts",
    ),
    Questao(
        "injecao",
        "Segurança da informação",
        """Questão 7. O código abaixo é vulnerável. Identifique a falha
e explique como corrigi-la.
|sql = "SELECT * FROM users WHERE login = '" + login + "'"
|cursor.execute(sql)""",
        "injeção de SQL; usar consulta parametrizada",
    ),
    Questao(
        "paginacao",
        "Sistemas operacionais",
        """Questão 8. Com 3 quadros de memória e substituição FIFO,
quantas faltas de página ocorrem na sequência
1, 2, 3, 4, 1, 2, 5?""",
        "7",
    ),
    Questao(
        "logica",
        "Arquitetura e lógica digital",
        """Questão 9. Simplifique a expressão booleana
F = (A · B) + (A · ¬B) e converta 10110110 (base 2)
para hexadecimal.""",
        "F = A; B6",
    ),
    Questao(
        "metricas",
        "Inteligência artificial",
        """Questão 10. Um classificador obteve VP = 40, FP = 10 e FN = 20.
Calcule a precisão e a revocação (recall).""",
        "precisão 0,80; revocação 0,667",
    ),
    Questao(
        "flexbox",
        "HTML e CSS",
        """Questão 11. Qual propriedade centraliza os itens na horizontal?
|<div class="menu">
|  <a href="#inicio">Início</a>
|</div>
|.menu { display: flex; ________: center; }""",
        "justify-content",
    ),
    Questao(
        "closure",
        "JavaScript",
        """Questão 12. O que aparece no console?
|const r = [1, 2, 3].map(x => x ** 2).filter(x => x % 2 !== 0);
|console.log(r.length, typeof null);""",
        "2 object",
    ),
]
