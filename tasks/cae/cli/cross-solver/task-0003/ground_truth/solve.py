import gmsh

gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.add("plate")
occ = gmsh.model.occ
rect = occ.addRectangle(0.0, 0.0, 0.0, 100.0, 100.0)
occ.synchronize()
right = []
for dim, tag in gmsh.model.getEntities(1):
    xmin, _ymin, _z, xmax, _ymax, _zmax = gmsh.model.occ.getBoundingBox(dim, tag)
    if abs(xmin - 100.0) < 1e-3 and abs(xmax - 100.0) < 1e-3:
        right.append(tag)
gmsh.model.addPhysicalGroup(1, right, tag=1, name="VCAX_AUDIT_0003")
gmsh.model.addPhysicalGroup(2, [rect], name="plate")
gmsh.option.setNumber("Mesh.MeshSizeMax", 2.0)
gmsh.option.setNumber("Mesh.MeshSizeMin", 0.5)
gmsh.option.setNumber("Mesh.Algorithm", 6)
gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
gmsh.model.mesh.generate(2)
gmsh.write("mesh.msh")
gmsh.finalize()

import numpy as np
from mpi4py import MPI
import basix.ufl
import ufl
from dolfinx import fem, io
from dolfinx.io import gmsh as gmshio
from dolfinx.fem import functionspace, dirichletbc, locate_dofs_topological
from dolfinx.mesh import locate_entities_boundary
from dolfinx.fem.petsc import LinearProblem
import meshio

meshdata = gmshio.read_from_msh("mesh.msh", MPI.COMM_WORLD, gdim=2)
mesh, ft = meshdata.mesh, meshdata.facet_tags
V = functionspace(mesh, ("Lagrange", 1, (2,)))
W, H, E0, NU = 100.0, 100.0, 210000.0, 0.3

left = locate_entities_boundary(mesh, 1, lambda x: np.isclose(x[0], 0.0))
Vx, Vy = V.sub(0), V.sub(1)
bc_x = dirichletbc(np.float64(0.0), locate_dofs_topological(Vx, 1, left), Vx)
bc_y = dirichletbc(np.float64(0.0), locate_dofs_topological(Vy, 1, left), Vy)

# traction on the challenge group: gmsh physical tag of VCAX_AUDIT_0003
mt = ft
ds = ufl.Measure("ds", domain=mesh, subdomain_data=mt)

def eps(w):
    return ufl.sym(ufl.grad(w))

x = ufl.SpatialCoordinate(mesh)
modulus = E0 * (1.0 + 0.5 * ufl.sin(ufl.pi * x[0] / W) * ufl.sin(ufl.pi * x[1] / H))
mu = modulus / (2.0 * (1.0 + NU))
lam = modulus * NU / ((1.0 + NU) * (1.0 - 2.0 * NU))
lam_star = 2.0 * lam * mu / (lam + 2.0 * mu)

def sigma(w):
    return 2.0 * mu * eps(w) + lam_star * ufl.tr(eps(w)) * ufl.Identity(2)

u = ufl.TrialFunction(V)
v = ufl.TestFunction(V)
# gmshio assigns facet tags from the physical groups in file order; the curve
# group of task-0003 is the first (and only) curve group -> tag 1.
a = ufl.inner(sigma(u), eps(v)) * ufl.dx
L = ufl.dot(ufl.as_vector((100.0, 0.0)), v) * ds(1)

problem = LinearProblem(
    a, L, bcs=[bc_x, bc_y],
    petsc_options_prefix="vcax_ss3_gold_",
    petsc_options={"ksp_type": "preonly", "pc_type": "lu"})
uh = problem.solve()

with io.XDMFFile(MPI.COMM_WORLD, "solution.xdmf", "w") as f:
    f.write_mesh(mesh)
    f.write_function(uh, 0.0)

# summary: mean ux over the challenge-group nodes (via meshio field_data)
mx = meshio.read("mesh.msh")
tag = int(mx.field_data["VCAX_AUDIT_0003"][0])
token_nodes = None
for block, tags in zip(mx.cells, mx.cell_data["gmsh:physical"]):
    if block.type == "line":
        sel = np.asarray(block.data, dtype=np.int64)[np.asarray(tags) == tag]
        if len(sel):
            token_nodes = np.unique(sel.ravel())
assert token_nodes is not None
dof_xy = uh.function_space.tabulate_dof_coordinates()[:, :2]
disp = uh.x.array.reshape(-1, 2)
vals = []
for nid in token_nodes:
    key = (round(float(mx.points[int(nid), 0]), 6),
           round(float(mx.points[int(nid), 1]), 6))
    for row in range(dof_xy.shape[0]):
        if (round(float(dof_xy[row, 0]), 6), round(float(dof_xy[row, 1]), 6)) == key:
            vals.append(disp[row, 0])
            break
assert vals, "token nodes not found in the solution"
Path = __import__("pathlib").Path
Path("summary.txt").write_text(f"{float(np.mean(vals))!r}\n")
