class A:
    def hello(self):
        print("A")

class B(A):
    def hello(self):
        print("B")

class C(A):
    def hello(self):
        super().hello()
        print("C")

class D(C, B):
    def hello(self):
        super().hello()
        print("D")
D().hello()