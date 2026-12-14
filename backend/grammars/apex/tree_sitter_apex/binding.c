// Point d'entrée Python de la grammaire Apex compilée seule (ticket d1b32028) : rend la
// grammaire à la bibliothèque `tree-sitter`, comme les paquets de grammaire officiels.
#include <Python.h>

typedef struct TSLanguage TSLanguage;

TSLanguage *tree_sitter_apex(void);

static PyObject *language(PyObject *Py_UNUSED(self), PyObject *Py_UNUSED(args)) {
    return PyCapsule_New(tree_sitter_apex(), "tree_sitter.Language", NULL);
}

static PyMethodDef methods[] = {
    {"language", language, METH_NOARGS, "La grammaire tree-sitter d'Apex."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef module = {
    .m_base = PyModuleDef_HEAD_INIT,
    .m_name = "_binding",
    .m_doc = NULL,
    .m_size = -1,
    .m_methods = methods,
};

PyMODINIT_FUNC PyInit__binding(void) {
    return PyModule_Create(&module);
}
